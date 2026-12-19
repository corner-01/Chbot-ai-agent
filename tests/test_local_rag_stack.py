"""Optional offline integration check for the full RAG dependencies."""

import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fakeredis

from app.agent import Chatbot
from memory.long_term import LongTermMemory
from memory.redis_history import RedisChatHistory
from rag import knowledge_retriever as knowledge
from scripts.check_memory import OfflineModel


@unittest.skipUnless(
    all(importlib.util.find_spec(name) for name in ("sentence_transformers", "pandas", "openpyxl")),
    "Install requirements.txt to exercise the local embedding model and Excel reader",
)
class LocalRetrievalStackTests(unittest.TestCase):
    def test_local_embeddings_fusion_and_memory_without_a_remote_database(self):
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "HF_HUB_OFFLINE": "1",
                    "EMBEDDING_DEVICE": "cpu",
                    "RERANKER_ENABLED": "false",
                    "VECTOR_STORE": "milvus",
                    "RAG_CHUNK_SIZE": "800",
                    "RAG_CHUNK_OVERLAP": "100",
                    "CHBOT_MEMORY_MIN_CONFIDENCE": "0.5",
                },
            )
        )
        from langchain_core.vectorstores import InMemoryVectorStore
        from openpyxl import Workbook
        from sentence_transformers import SentenceTransformer
        from sentence_transformers.sentence_transformer.modules import BoW

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = root / "qa"
        folder.mkdir()
        # Include unknown identifiers in the tiny local vocabulary so the query has
        # a non-zero vector even when the corresponding device has no documentation.
        words = ["ITEM-A1", "ITEM-A2", "ITEM-A3", "E20", "E21", "E.20", "E.21", "故障"]
        encoder = SentenceTransformer(
            modules=[BoW(vocab=words)], device="cpu", local_files_only=True
        )
        encoder.save_pretrained(str(root / "encoder"))
        record = {
            "instruction": "ITEM-A1 故障 E.20",
            "output": "这是合成的测试内容，用来验证设备检索。",
            "章节": "示例",
            "页码": 18,
            "链接": "https://example.test/manual",
        }
        (folder / "manual.json").write_text(json.dumps([record]), encoding="utf8")
        book = Workbook()
        book.active.append(["问题", "答案", "章节", "页码"])
        book.active.append(["ITEM-A2 故障 E.21", "另一条合成的示例记录供检索。", "目录", 19])
        book.save(folder / "other.xlsx")
        book.close()
        os.environ.update(KNOWLEDGE_FILE=str(folder), EMBEDDING_MODEL_PATH=str(root / "encoder"))

        def temporary_store(*, embeddings, documents, **_):
            return InMemoryVectorStore.from_documents(documents, embeddings), "memory", True

        with (
            patch.object(knowledge, "_knowledge_retriever_cache", None),
            patch.object(knowledge, "create_or_load_vector_store", side_effect=temporary_store),
        ):
            retriever = knowledge.get_knowledge_retriever(raise_on_error=True)
        self.assertEqual(
            retriever.base_retriever.invoke("ITEM-A1 故障 E.20")[0].metadata["page"], 18
        )
        self.assertEqual(retriever.invoke("ITEM-A2 E21")[0].metadata["page"], 19)
        self.assertFalse(retriever.invoke("ITEM-A3 E21"))

        redis = self.enterContext(fakeredis.FakeRedis(decode_responses=True))
        for question in ("ITEM-A1 故障 E20", "它怎么处理？", "上次那个故障怎么处理？"):
            history = RedisChatHistory("demo", client=redis)
            if "上次" in question:
                self.assertTrue(history.clear_session())
            bot = Chatbot(
                "demo",
                history=history,
                long_term=LongTermMemory(root / "mem.db"),
                retriever=retriever,
                model=OfflineModel(),
            )
            result = bot.run(question)
            self.assertEqual(result["sources"], [record["链接"]])
            self.assertEqual(result["citations"][0]["page"], 18)
            self.assertEqual(result["output"], record["output"])
