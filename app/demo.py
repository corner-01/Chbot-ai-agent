"""Offline adapter. The operator must explicitly select a local corpus."""

import os
from collections import Counter
from pathlib import Path

import numpy as np

from rag.hybrid_search import HybridSearchEngine, tokenize


class HandbookVectors:
    """Local cosine baseline for the small demo. No neural model or external service."""

    def __init__(self, documents):
        self.documents = documents
        terms = {t for doc in documents for t in tokenize(doc.page_content)}
        self.vocabulary = {term: i for i, term in enumerate(sorted(terms))}
        self.matrix = np.stack([self.vector(doc.page_content) for doc in documents])

    def vector(self, text):
        result = np.zeros(len(self.vocabulary), dtype=np.float32)
        for term, count in Counter(tokenize(text)).items():
            if term in self.vocabulary:
                result[self.vocabulary[term]] = 1 + np.log(count)
        return result / max(1.0, float(np.linalg.norm(result)))

    def invoke(self, query):
        scores = self.matrix @ self.vector(query)
        return [self.documents[i] for i in np.argsort(-scores, kind="stable") if scores[i] > 0]


class Handbook:
    active_backend = "local-hybrid"

    def __init__(self, folder=None):
        self.documents = []
        self.engine = None
        if folder is None:
            folder = os.getenv("CHBOT_LOCAL_KNOWLEDGE", "").strip()
        if not folder:
            return
        from rag.knowledge_retriever import _load_knowledge_corpus

        chunks, parents = _load_knowledge_corpus(Path(folder))
        if chunks:
            self.documents = list(parents.values()) or chunks
            self.engine = HybridSearchEngine(
                None,
                HandbookVectors(chunks),
                documents=chunks,
                parent_documents=parents,
                dense_weight=0.5,
                lexical_weight=1.5,
                rrf_k=80,
                final_k=2,
            )

    def search(self, query):
        return self.invoke(query) if query.strip() else self.documents[:100]

    def invoke(self, query):
        return self.engine.search(query) if self.engine else []


class HandbookAnswers:
    """Extractive fallback without model calls or a predefined answer bank."""

    def answer(self, doc, language, style):
        from app.answers import extract_standard_answer

        return extract_standard_answer(doc.page_content) or doc.page_content[:2000]
