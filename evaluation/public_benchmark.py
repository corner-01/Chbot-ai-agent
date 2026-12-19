"""Evaluate the actual retrieval and LangGraph QA paths against fictional public data."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from statistics import fmean
from types import SimpleNamespace

from evaluation.retrieval_benchmark import first_relevant_rank
from evaluation.synthetic import generate_suite as load_public
from evaluation.synthetic import write_suite


def retrieval_stats(ranks: list[int], negatives: list[bool]) -> dict:
    """Zero rank is a miss. Only answerable queries contribute to recall or MRR."""
    return {
        "answerable": len(ranks),
        "unanswerable": len(negatives),
        "recall_at_1": fmean(r == 1 for r in ranks),
        "recall_at_2": fmean(0 < r <= 2 for r in ranks),
        "mrr": fmean(1 / r if r else 0 for r in ranks),
        "no_answer_accuracy": fmean(negatives),
    }


def answer_result(case, answer, hits, handoff):
    missing = [fact for fact in case["facts"] if fact not in answer]
    source_ok = first_relevant_rank(case, hits) == 1
    return {
        "missing": missing,
        "first_source_ok": source_ok,
        "passed": source_ok and not missing and not handoff,
    }


class StandardAnswersOnly:
    """A public QA benchmark must never quietly invoke an external provider."""

    def stream(self, prompt):
        raise RuntimeError("Expected a local handbook answer, received a generation request")


def build_retriever(backend):
    from rag.knowledge_retriever import _load_knowledge_corpus, get_knowledge_retriever

    if backend == "lite":
        return get_knowledge_retriever(raise_on_error=True)

    from app.demo import HandbookVectors
    from rag.hybrid_search import HybridSearchEngine

    chunks, parents = _load_knowledge_corpus(Path(os.environ["KNOWLEDGE_FILE"]))
    engine = HybridSearchEngine(
        None,
        HandbookVectors(chunks),
        documents=chunks,
        parent_documents=parents,
        dense_weight=0.5,
        lexical_weight=1.5,
        rrf_k=80,
        final_k=2,
    )
    return SimpleNamespace(invoke=engine.search, active_backend="local-hybrid")


def run(args):
    from app.agent import Chatbot
    from app.answers import retrieval_debug_payload
    from app.skills import SkillRegistry
    from memory.long_term import LongTermMemory

    _, retrieval, answers = load_public()
    model = StandardAnswersOnly()
    if args.ragas:
        from app.providers import build_chat_model, provider_status
        from rag.evaluator import RAGAS_AVAILABLE

        if not RAGAS_AVAILABLE or not provider_status().get("available"):
            raise RuntimeError("RAGAS and a running Ollama with the selected model are required")
        model = build_chat_model()

    retriever = build_retriever(args.backend)
    skills = SkillRegistry()
    memory = LongTermMemory()
    details = []
    ranks, negatives, checks = [], [], []
    reranked = 0
    for case in retrieval + answers:
        query = case["query"]
        result = {"name": case["name"], "query": query}
        if "facts" in case:
            bot = Chatbot(
                case["name"], model=model, retriever=retriever, long_term=memory, skills=skills
            )
            reply = bot.run(query, evaluate_ragas=args.ragas, ground_truth=case["reference"])
            docs = reply["_documents"]
            hit_list = retrieval_debug_payload(docs)
            check = answer_result(case, reply["output"], hit_list, reply["handoff"])
            checks.append(check)
            result.update(
                check, answer=reply["output"], skill=reply["skill"], error_code=reply["error_code"]
            )
            if args.ragas:
                result["ragas"] = reply["ragas"]
        else:
            docs = retriever.invoke(query)
            if case.get("expect_empty"):
                negatives.append(not docs)
                result.update(expect_empty=True, passed=not docs)
            else:
                rank = first_relevant_rank(case, retrieval_debug_payload(docs))
                ranks.append(rank)
                result.update(rank=rank, passed=rank == 1)
        if any(doc.metadata.get("retrieval_mode") == "bm25-fallback" for doc in docs):
            raise RuntimeError(
                "Dense retrieval failed. Refusing to report fallback as a hybrid run"
            )
        if args.rerank and docs:
            if any(doc.metadata.get("reranker_score") is None for doc in docs):
                raise RuntimeError("Reranking was requested but no reranker score was recorded")
            reranked += 1
        result["rows"] = [d.metadata.get("row") for d in docs]
        if args.rerank:
            result["reranker_scores"] = [d.metadata.get("reranker_score") for d in docs]
        if "expected_row" in case:
            result["expected_row"] = case["expected_row"]
        details.append(result)
    if args.rerank and not reranked:
        raise RuntimeError("No successful reranking call")
    summary = {
        "backend": args.backend,
        "reranked_queries": reranked,
        "retrieval": retrieval_stats(ranks, negatives),
        "answers": {
            "total": len(checks),
            "passed": sum(c["passed"] for c in checks),
            "first_source_accuracy": fmean(c["first_source_ok"] for c in checks),
            "all_facts_present": fmean(not c["missing"] for c in checks),
        },
    }
    if args.ragas:
        scores = [d["ragas"] for d in details if "ragas" in d]
        summary["ragas"] = {}
        for metric in ("faithfulness", "answer_relevancy", "context_recall"):
            valid = [s[metric] for s in scores if isinstance(s.get(metric), (int, float))]
            summary["ragas"][metric] = {
                "mean": fmean(valid) if valid else None,
                "scored": len(valid),
                "total": len(scores),
            }
    args.out.parent.mkdir(exist_ok=True, parents=True)
    args.out.write_text(
        json.dumps({"summary": summary, "details": details}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("Report:", args.out)
    if args.ragas and any(not m["scored"] for m in summary["ragas"].values()):
        raise RuntimeError("Some RAGAS metrics have no valid scores. See the detailed report")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("local", "lite"), default="local")
    parser.add_argument("--rerank", action="store_true", help="Require the local BGE cross-encoder")
    parser.add_argument(
        "--ragas", action="store_true", help="Use a local Ollama judge and embedding model"
    )
    parser.add_argument("--out", type=Path, default=Path("evaluation/results/public.json"))
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if (args.rerank or args.ragas) and args.backend != "lite":
        parser.error("--rerank and --ragas require --backend lite")

    # Running in a child also releases Milvus / Arrow file locks before Windows cleanup.
    if not args.worker:
        with tempfile.TemporaryDirectory(prefix="chbot-eval-") as folder:
            return subprocess.call(
                [
                    sys.executable,
                    "-X",
                    "utf8",
                    "-m",
                    "evaluation.public_benchmark",
                    *sys.argv[1:],
                    "--worker",
                    folder,
                ]
            )
    # Do not use a live collection, local extensions, Redis or the user's memory DB.
    generated = args.worker / "synthetic"
    write_suite(generated)
    os.environ.update(
        PYTHON_DOTENV_DISABLED="1",
        CHBOT_REDIS_ENABLED="false",
        CHBOT_SKILLS_DIR=str(args.worker / "skills"),
        CHBOT_ENABLE_WEB_TOOLS="false",
        CHBOT_MEMORY_DB_PATH=str(args.worker / "memory.db"),
        CHBOT_PROVIDER="ollama",
        OLLAMA_BASE_URL="http://127.0.0.1:11434",
        RAGAS_DO_NOT_TRACK="true",
        HF_HUB_OFFLINE="1",
        TOKENIZERS_PARALLELISM="false",
        KNOWLEDGE_FILE=str(generated / "knowledge"),
        VECTOR_STORE="milvus",
        MILVUS_URI="http://127.0.0.1:19530",
        MILVUS_COLLECTION="chbot_public_eval",
        MILVUS_LITE_PATH=(args.worker / "benchmark.db").as_posix(),
        EMBEDDING_DEVICE="cpu",
        RERANKER_ENABLED=str(args.rerank).lower(),
    )
    for var in ("MKL_NUM_THREADS", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ.setdefault(var, "3")
    run(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
