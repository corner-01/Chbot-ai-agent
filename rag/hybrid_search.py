import heapq
import logging
import math
import os
import re
import threading
from collections import Counter, OrderedDict, defaultdict
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from langchain_core.documents import Document

from rag.evidence import EvidenceScope, question_key
from rag.identifiers import extract_fault_codes, extract_model, extract_models

LOG = logging.getLogger(__name__)
URL_PATTERN = re.compile(r"https?://[^\s\])]+")


def tokenize(text: str) -> List[str]:
    """Tokenize mixed Chinese/English technical text without extra packages."""
    normalized = (text or "").lower()
    # Treat "NO.1", "NO. 1" and "NO。1" as the same technical token.
    normalized = re.sub(r"\bno[.。]?\s*(\d+)", r"no.\1", normalized)
    tokens = re.findall(r"[a-z0-9]+(?:[-_./~][a-z0-9]+)*", normalized)
    for run in re.findall(r"[\u4e00-\u9fff]+", normalized):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[index : index + 2] for index in range(len(run) - 1))
            if len(run) <= 8:
                tokens.append(run)
    # Normalize only technical identifiers so formatting variants share BM25 postings.
    tokens.extend(f"model:{m}" for m in extract_models(text))
    tokens.extend(f"fault:{c}" for c in sorted(extract_fault_codes(text)))
    return tokens


def qa_weighted_tokens(text: str) -> List[str]:
    """Give the question part of a Q&A document extra lexical weight."""
    all_tokens = tokenize(text)
    answer_match = re.search(r"(?:答案|answer)\s*[:：]", text, flags=re.IGNORECASE)
    if answer_match:
        all_tokens.extend(tokenize(text[: answer_match.start()]))
    return all_tokens


def _keyword_boost(query: str, text: str) -> float:
    """Bounded multiplicative boost before the cross-encoder, never bypassing its guard."""
    question = re.split(r"\n\s*(?:答案|answer)\s*[:：]", text, maxsplit=1, flags=re.I)[0]
    question = re.sub(r"^\s*(?:问题|question)\s*[:：]", "", question, flags=re.I)
    if question_key(question) == question_key(query):
        return 0.25
    terms = set(tokenize(query))
    coverage = len(terms.intersection(tokenize(question))) / max(1, len(terms))
    return 0.05 * coverage


class BM25Index:
    def __init__(self, documents: Sequence[Document], k1: float = 1.5, b: float = 0.75):
        self.documents = list(documents)
        self.k1 = k1
        self.b = b
        self.doc_lengths: List[int] = []
        self.postings: Dict[str, List[Tuple[int, int]]] = defaultdict(list)
        document_frequency: Counter = Counter()

        for index, document in enumerate(self.documents):
            term_frequency = Counter(qa_weighted_tokens(document.page_content))
            length = sum(term_frequency.values())
            self.doc_lengths.append(length)
            for term, frequency in term_frequency.items():
                self.postings[term].append((index, frequency))
                document_frequency[term] += 1

        self.document_count = len(self.documents)
        self.average_length = (
            sum(self.doc_lengths) / self.document_count if self.document_count else 1.0
        )
        self.idf = {
            term: math.log(1.0 + (self.document_count - frequency + 0.5) / (frequency + 0.5))
            for term, frequency in document_frequency.items()
        }

    def search(self, query: str, top_k: int = 20) -> List[Document]:
        if not self.documents:
            return []

        scores: Dict[int, float] = defaultdict(float)
        for term, query_frequency in Counter(tokenize(query)).items():
            idf = self.idf.get(term)
            if idf is None:
                continue
            for document_index, term_frequency in self.postings.get(term, []):
                document_length = self.doc_lengths[document_index]
                denominator = term_frequency + self.k1 * (
                    1.0 - self.b + self.b * document_length / self.average_length
                )
                scores[document_index] += (
                    idf * term_frequency * (self.k1 + 1.0) / denominator * query_frequency
                )

        best = heapq.nlargest(top_k, scores.items(), key=lambda item: item[1])
        output = []
        for document_index, score in best:
            source = self.documents[document_index]
            metadata = dict(source.metadata)
            metadata["bm25_score"] = float(score)
            output.append(Document(page_content=source.page_content, metadata=metadata))
        return output


class LocalCPUReranker:
    """Lazy local CrossEncoder that never occupies CUDA memory."""

    def __init__(self, model_path: str, batch_size: int = 2, max_length: int = 512):
        self.model_path = model_path
        self.batch_size = batch_size
        self.max_length = max_length
        self._model = None
        self._lock = threading.Lock()
        self.disabled_reason: Optional[str] = None

    @property
    def available(self) -> bool:
        return bool(self.model_path and os.path.isdir(self.model_path))

    def _load(self):
        if self._model is not None or self.disabled_reason:
            return self._model
        if not self.available:
            self.disabled_reason = "本地 Reranker 模型目录不存在"
            return None

        with self._lock:
            if self._model is not None or self.disabled_reason:
                return self._model
            try:
                from sentence_transformers import CrossEncoder

                self._model = CrossEncoder(
                    self.model_path,
                    device="cpu",
                    local_files_only=True,
                    max_length=self.max_length,
                )
                print("[OK] CPU Reranker 加载成功")
            except Exception as exc:
                self.disabled_reason = type(exc).__name__
                print(f"[WARN] CPU Reranker 加载失败，降级使用 RRF ({type(exc).__name__})")
        return self._model

    def rank(
        self,
        query: str,
        documents: Sequence[Document],
        *,
        passages: Mapping[str, str] | None = None,
    ) -> List[Document]:
        model = self._load()
        if model is None or not documents:
            return list(documents)

        pairs = [
            [
                query,
                self._comparison_text(
                    document, (passages or {}).get(HybridSearchEngine._record_id(document), "")
                ),
            ]
            for document in documents
        ]
        try:
            with self._lock:
                scores = model.predict(
                    pairs,
                    batch_size=self.batch_size,
                    show_progress_bar=False,
                )
            ranked = []
            for document, score in zip(documents, scores, strict=True):
                metadata = dict(document.metadata)
                metadata["reranker_score"] = float(score)
                ranked.append(Document(page_content=document.page_content, metadata=metadata))
            return sorted(
                ranked,
                key=lambda document: document.metadata.get("reranker_score", float("-inf")),
                reverse=True,
            )
        except Exception as exc:
            print(f"[WARN] CPU Reranker 推理失败，降级使用 RRF ({type(exc).__name__})")
            return list(documents)

    @staticmethod
    def _comparison_text(document: Document, scoped_parent: str = "") -> str:
        """Keep answer-side evidence, and the original QA title for mid-record hits."""
        text = document.page_content
        if scoped_parent:
            if text not in scoped_parent:
                # Never rescore a mixed parent using a competing model's passage.
                text = scoped_parent
            elif not scoped_parent.startswith(text):
                heading = scoped_parent.splitlines()[0]
                if re.match(r"^\s*(?:问题|question)\s*[:：]|^#{1,6}\s", heading, flags=re.I):
                    text = heading[:160] + "\n" + text
        return re.sub(r"^\s*(?:问题|question)\s*[:：]\s*", "", text, count=1, flags=re.I).strip()


class HybridSearchEngine:
    def __init__(
        self,
        vectorstore: Any,
        dense_retriever: Any,
        documents: Optional[Sequence[Document]] = None,
        parent_documents: Optional[Mapping[str, Document]] = None,
        reranker_path: Optional[str] = None,
        dense_k: int = 20,
        lexical_k: int = 20,
        rerank_k: int = 10,
        final_k: int = 3,
        rrf_k: float = 60.0,
        dense_weight: float = 1.0,
        lexical_weight: float = 1.0,
        rerank_relative_threshold: float = 0.8,
        rerank_absolute_threshold: float = 0.1,
        rerank_min_score: float = -1.0,
        rerank_tie_epsilon: float = 0.0001,
        parent_full_max_chars: int = 12000,
        cache_size: int = 128,
    ):
        self.vectorstore = vectorstore
        self.dense_retriever = dense_retriever
        self.dense_k = dense_k
        self.lexical_k = lexical_k
        self.rerank_k = rerank_k
        self.final_k = final_k
        self.rrf_k = rrf_k
        self.dense_weight = dense_weight
        self.lexical_weight = lexical_weight
        self.rerank_relative_threshold = rerank_relative_threshold
        self.rerank_absolute_threshold = rerank_absolute_threshold
        self.rerank_min_score = rerank_min_score
        self.rerank_tie_epsilon = rerank_tie_epsilon
        self.parent_full_max_chars = parent_full_max_chars
        self.cache_size = cache_size
        self._cache: OrderedDict[str, List[Document]] = OrderedDict()
        self._cache_lock = threading.Lock()

        documents = self._load_lexical_documents(vectorstore, documents)
        self._source_backed = parent_documents is not None
        self.parent_documents = {
            str(record_id): Document(
                page_content=document.page_content,
                metadata=dict(document.metadata or {}),
            )
            for record_id, document in (parent_documents or {}).items()
        }

        self.bm25 = BM25Index(documents)
        enabled = os.getenv("RERANKER_ENABLED", "true").lower() not in {
            "0",
            "false",
            "no",
        }
        self.reranker = LocalCPUReranker(reranker_path) if enabled and reranker_path else None
        print(f"[OK] 混合检索索引已建立: {len(documents)} 条文档")

    def configure(
        self,
        *,
        dense_retriever: Any,
        dense_k: int,
        lexical_k: int,
        rerank_k: int,
        final_k: int,
        rrf_k: float,
        dense_weight: float,
        lexical_weight: float,
        rerank_relative_threshold: float,
        rerank_absolute_threshold: float,
        rerank_min_score: float,
        rerank_tie_epsilon: Optional[float] = None,
    ) -> None:
        """Apply one retrieval configuration and invalidate cached results."""
        if min(dense_k, lexical_k, rerank_k, final_k) < 1:
            raise ValueError("retrieval candidate counts must be positive")
        if rrf_k <= 0 or dense_weight <= 0 or lexical_weight <= 0:
            raise ValueError("RRF constants and branch weights must be positive")
        if not 0.0 <= rerank_relative_threshold <= 1.0:
            raise ValueError("rerank relative threshold must be between 0 and 1")

        self.dense_retriever = dense_retriever
        self.dense_k = dense_k
        self.lexical_k = lexical_k
        self.rerank_k = rerank_k
        self.final_k = final_k
        self.rrf_k = rrf_k
        self.dense_weight = dense_weight
        self.lexical_weight = lexical_weight
        self.rerank_relative_threshold = rerank_relative_threshold
        self.rerank_absolute_threshold = rerank_absolute_threshold
        self.rerank_min_score = rerank_min_score
        if rerank_tie_epsilon is not None:
            if rerank_tie_epsilon < 0:
                raise ValueError("rerank tie epsilon cannot be negative")
            self.rerank_tie_epsilon = rerank_tie_epsilon
        with self._cache_lock:
            self._cache.clear()

    @staticmethod
    def _load_lexical_documents(
        vectorstore: Any,
        documents: Optional[Sequence[Document]],
    ) -> List[Document]:
        """Load BM25 input without depending on a vector-store-specific API.

        Milvus does not expose a portable API for returning every source
        document. Passing the already-split source documents keeps BM25
        independent from vector-store implementation details. The optional
        ``get()`` branch supports lightweight test doubles.
        """
        if documents is not None:
            source_documents = list(documents)
        elif hasattr(vectorstore, "get"):
            payload = vectorstore.get(include=["documents", "metadatas"])
            source_documents = [
                Document(page_content=content, metadata=dict(metadata or {}))
                for content, metadata in zip(
                    payload.get("documents", []), payload.get("metadatas", []), strict=True
                )
                if content
            ]
        else:
            source_documents = []

        output = []
        for document in source_documents:
            if not document.page_content:
                continue
            metadata = dict(document.metadata or {})
            metadata.setdefault("model", extract_model(document.page_content))
            output.append(Document(page_content=document.page_content, metadata=metadata))
        return output

    @staticmethod
    def _document_key(document: Document) -> str:
        text = document.page_content.strip()
        if not text:
            return ""
        return f"{HybridSearchEngine._record_id(document)}\0{text}"

    @staticmethod
    def _record_id(document: Document) -> str:
        """Resolve parent identity, including chunks from an older Milvus index."""
        metadata = document.metadata or {}
        record_id = str(metadata.get("record_id", "")).strip()
        if record_id:
            return record_id
        source = str(metadata.get("source", "")).strip()
        if not source:
            return ""
        row = metadata.get("row")
        return f"{source}::row:{row}" if row is not None else f"{source}::document"

    def _restore_parent_documents(
        self,
        documents: Sequence[Document],
        *,
        limit: int,
        query: str = "",
    ) -> List[Document]:
        """Expand ranked children, keeping the original evidence location and score provenance."""
        restored = []
        seen = set()
        scope = EvidenceScope.for_text(query)
        for child in documents:
            record_id = self._record_id(child)
            key = record_id or self._document_key(child)
            if key in seen:
                continue
            parent = self.parent_documents.get(record_id)
            content = scope.parent_text(child, parent)
            if not content:
                continue
            original = (parent or child).page_content
            meta = {**child.metadata, **(parent.metadata if parent else {})}
            # The source may have retained the same text while removing a
            # chapter number or link. Never bring that stale location back.
            if parent is not None:
                for field in ("source", "row", "chapter", "page", "url"):
                    if field not in parent.metadata:
                        meta.pop(field, None)
            if record_id:
                meta["record_id"] = record_id
            meta["parent_restored"] = parent is not None
            meta["parent_total_chars"] = len(original)
            meta["parent_section_extracted"] = content != original
            if "start_index" in child.metadata:
                meta["matched_start_index"] = child.metadata["start_index"]
            if len(content) > self.parent_full_max_chars:
                section = self._extract_markdown_section(content, query)
                if section and scope.isolate(section):
                    content = section
                    meta["parent_section_extracted"] = True
            if len(content) > self.parent_full_max_chars:
                content = scope.window(content, child, self.parent_full_max_chars)
                meta["parent_windowed"] = True
                if not scope.isolate(content):
                    continue
            meta["model"] = extract_model(content)
            seen.add(key)
            restored.append(Document(page_content=content, metadata=meta))
            if len(restored) >= limit:
                break
        return restored

    @staticmethod
    def _normalize_heading(value: str) -> str:
        value = re.sub(r"<[^>]+>", " ", value or "")
        value = re.sub(r"[*_`#]+", " ", value)
        return re.sub(r"\s+", " ", value).strip().lower()

    @classmethod
    def _extract_markdown_section(cls, parent_content: str, query: str) -> str:
        """Extract the exact Markdown heading section requested by a path query."""
        answer_match = re.search(
            r"(?:^|\n)\s*(?:答案|answer)\s*[:：]\s*",
            parent_content or "",
            flags=re.IGNORECASE,
        )
        body = parent_content[answer_match.end() :] if answer_match else parent_content
        headings = list(re.finditer(r"(?m)^#{1,6}\s+(.+?)\s*$", body))
        query_key = cls._normalize_heading(query)
        matching = []
        for index, heading in enumerate(headings):
            heading_key = cls._normalize_heading(heading.group(1))
            if not heading_key:
                continue
            if heading_key == query_key:
                priority = 3
            elif heading_key in query_key:
                priority = 2
            elif query_key in heading_key:
                priority = 1
            else:
                continue
            matching.append((priority, len(heading_key), index, heading))
        if not matching:
            return ""

        _, _, index, heading = max(
            matching,
            key=lambda item: (item[0], item[1]),
        )
        end = headings[index + 1].start() if index + 1 < len(headings) else len(body)
        section = body[heading.start() : end].strip()
        if len(section) < 20:
            return ""
        return section

    @staticmethod
    def _is_asset_request(query: str) -> bool:
        return bool(re.search(r"链接|网址|图片|文档|下载|url|link|image|pdf|download", query, re.I))

    @staticmethod
    def _is_url_only_answer(document: Document) -> bool:
        content = document.page_content or ""
        answer_match = re.search(
            r"(?:^|\n)\s*(?:答案|answer)\s*[:：]\s*",
            content,
            flags=re.IGNORECASE,
        )
        answer = content[answer_match.end() :] if answer_match else content
        answer_without_urls = URL_PATTERN.sub("", answer)
        answer_without_punctuation = re.sub(r"[\s\W_]+", "", answer_without_urls, flags=re.UNICODE)
        return bool(URL_PATTERN.search(answer)) and len(answer_without_punctuation) < 5

    @staticmethod
    def _copy_documents(documents: Sequence[Document]) -> List[Document]:
        return [
            Document(page_content=document.page_content, metadata=dict(document.metadata))
            for document in documents
        ]

    def _get_cached(self, query: str) -> Optional[List[Document]]:
        with self._cache_lock:
            cached = self._cache.get(query)
            if cached is None:
                return None
            self._cache.move_to_end(query)
            return self._copy_documents(cached)

    def _set_cached(self, query: str, documents: Sequence[Document]):
        with self._cache_lock:
            self._cache[query] = self._copy_documents(documents)
            self._cache.move_to_end(query)
            while len(self._cache) > self.cache_size:
                self._cache.popitem(last=False)

    def _rerank_tie_key(self, document: Document) -> tuple[float, float]:
        score = document.metadata.get("reranker_score")
        if score is None or not math.isfinite(float(score)):
            score_bucket = float("-inf")
        else:
            score_bucket = math.floor(float(score) / self.rerank_tie_epsilon)
        return (
            score_bucket,
            float(document.metadata.get("rrf_score", float("-inf"))),
        )

    def search(self, query: str) -> List[Document]:
        cached = self._get_cached(query)
        if cached is not None:
            return cached

        if not query.strip():
            self._set_cached(query, [])
            return []

        candidates = {}
        rrf_scores: Dict[str, float] = defaultdict(float)
        degraded = False
        for expanded in (query,):
            lexical = self.bm25.search(expanded, top_k=self.lexical_k)
            try:
                dense = self.dense_retriever.invoke(expanded)[: self.dense_k]
            except Exception as exc:
                # A temporary Milvus failure must not poison the healthy retrieval cache.
                if not self.bm25.documents:
                    raise
                LOG.warning("Dense retrieval unavailable (%s), using BM25", type(exc).__name__)
                dense = []
                degraded = True
            for branch, ranking, weight in (
                ("dense_rank", dense, self.dense_weight),
                ("bm25_rank", lexical, self.lexical_weight),
            ):
                voted = set()
                for rank, document in enumerate(ranking, start=1):
                    key = self._document_key(document)
                    if not key or key in voted:
                        continue
                    voted.add(key)
                    if key not in candidates:
                        candidates[key] = Document(
                            page_content=document.page_content, metadata=dict(document.metadata)
                        )
                    hit = candidates[key]
                    for field, value in document.metadata.items():
                        if hit.metadata.get(field) in (None, "") or field == "bm25_score":
                            hit.metadata[field] = value
                    hit.metadata[branch] = min(rank, hit.metadata.get(branch, rank))
                    rrf_scores[key] += weight / (self.rrf_k + rank)

        scope = EvidenceScope.for_text(query)
        parents = {}
        matching_models = set()
        for key, child in list(candidates.items()):
            rid = self._record_id(child)
            parent = self.parent_documents.get(rid)
            if parent is not None:
                if rid not in parents:
                    parents[rid] = scope.isolate(parent.page_content)
                valid = scope.compatible(child, parents[rid], parent)
            elif self._source_backed:
                # A loaded source corpus is authoritative, including an empty one.
                # A deleted file may still have vectors in a previous collection.
                valid = False
            else:
                valid = scope.isolate(child.page_content)
            if not valid:
                del candidates[key]
            elif scope.codes and not scope.models:
                matching_models.update(extract_models(parents.get(rid, child.page_content)))
                if len(matching_models) > 1:
                    # An alarm code can mean different things on different products.
                    return []
        if not candidates:
            return []

        if not self._is_asset_request(query):
            informative_keys = [
                key
                for key, document in candidates.items()
                if not self._is_url_only_answer(document)
            ]
            if informative_keys:
                candidates = {key: candidates[key] for key in informative_keys}

        fused_documents = []
        for key, document in candidates.items():
            metadata = dict(document.metadata)
            metadata.setdefault("model", extract_model(document.page_content))
            metadata["rrf_score"] = float(rrf_scores[key])
            passage = parents.get(self._record_id(document), "")
            first_line = passage.partition("\n")[0]
            ranking_text = (
                first_line
                if re.match(r"^\s*(?:问题|question)\s*[:：]", first_line, re.I)
                else document.page_content
            )
            metadata["keyword_boost"] = _keyword_boost(query, ranking_text)
            metadata["exact_match"] = question_key(query) == question_key(ranking_text)
            metadata["hybrid_score"] = metadata["rrf_score"] * (1 + metadata["keyword_boost"])
            metadata["retrieval_mode"] = "bm25-fallback" if degraded else "hybrid"
            fused_documents.append(Document(page_content=document.page_content, metadata=metadata))
        fused_documents.sort(
            key=lambda doc: doc.metadata["hybrid_score"],
            reverse=True,
        )

        rerank_candidates = fused_documents[: self.rerank_k]
        if self.reranker is not None:
            rerank_candidates = self.reranker.rank(query, rerank_candidates, passages=parents)
            if self.rerank_tie_epsilon > 0:
                rerank_candidates.sort(
                    key=self._rerank_tie_key,
                    reverse=True,
                )

        # CrossEncoder 为单标签相关性模型时通常返回非负分数。
        # 使用相对阈值剔除明显落后的候选，同时至少保留第一名。
        selected_candidates = rerank_candidates
        if rerank_candidates and "reranker_score" in rerank_candidates[0].metadata:
            best_score = rerank_candidates[0].metadata["reranker_score"]
            if not math.isfinite(best_score) or best_score < self.rerank_min_score:
                return []
            if best_score > 0:
                relative_threshold = max(
                    best_score * self.rerank_relative_threshold,
                    self.rerank_absolute_threshold,
                )
                selected_candidates = [
                    document
                    for document in rerank_candidates
                    if document.metadata.get("reranker_score", float("-inf")) >= relative_threshold
                ]
        result = self._restore_parent_documents(
            selected_candidates or rerank_candidates[:1],
            limit=self.final_k,
            query=query,
        )
        if not degraded:
            self._set_cached(query, result)
        return self._copy_documents(result)
