import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from langchain_core.documents import Document

from app.answers import source_references
from rag.hybrid_search import HybridSearchEngine, extract_fault_codes, extract_model
from rag.knowledge_retriever import _json_qa_document, _load_knowledge_corpus


class DenseCandidates:
    def __init__(self, docs):
        self.docs = docs

    def invoke(self, _query):
        return self.docs


class SupportRetrievalTests(unittest.TestCase):
    def test_chunk_retrieval_restores_answer_and_citations_from_source_file(self):
        record = {
            "instruction": "ITEM-A1 告警 E.021",
            "output": "这是合成的示例说明。" * 18 + "父级记录末尾。",
            "章节": "告警",
            "页码": 17,
            "链接": "https://example.test/manual",
        }
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {"RAG_CHUNK_SIZE": "48", "RAG_CHUNK_OVERLAP": "6"}),
        ):
            Path(tmp, "manual.json").write_text(json.dumps([record]), encoding="utf-8")
            chunks, parents = _load_knowledge_corpus(tmp)
        self.assertGreater(len(chunks), 1)
        search = HybridSearchEngine(
            None, DenseCandidates([]), documents=chunks, parent_documents=parents
        )
        hits = search.search("ITEM-A1 告警 E021")
        self.assertEqual(len(hits), 1)
        self.assertTrue(hits[0].metadata["parent_restored"])
        self.assertTrue(hits[0].page_content.endswith("父级记录末尾。"))
        links, citations = source_references(hits)
        self.assertEqual(links, [record["链接"]])
        self.assertEqual(citations[0]["source"], "manual.json")
        self.assertEqual(citations[0]["chapter"], "告警")
        self.assertEqual(citations[0]["page"], 17)
        self.assertFalse(search.search("ITEM-A2 告警 E021"))

    def test_equivalent_device_and_alarm_forms_normalize_without_matching_ordinary_words(self):
        self.assertEqual(extract_model("设备 item – a1 并网"), "ITEM-A1")
        self.assertEqual(extract_model("successfully installed"), "")
        self.assertEqual(
            extract_fault_codes("报警 e021，E.021，F-16，12.5V，ITEM-E21"), {"E.021", "F.16"}
        )

    def test_equivalent_fault_codes_recall_and_unknown_models_still_refuse(self):
        docs = [
            Document(page_content="ITEM-A1 电池 E.021 权威示例"),
            Document(page_content="ITEM-A2 电池 E.022"),
        ]
        search = HybridSearchEngine(None, DenseCandidates(docs), documents=docs)
        result = search.search("item–a1 报错 E021")
        self.assertEqual([doc.page_content for doc in result], [docs[0].page_content])
        self.assertEqual(search.search("ITEM-A99 报错 E021"), [])
        self.assertEqual(search.search("ITEM-A1 报错 E022"), [])

    def test_exact_question_is_boosted_above_loose_dense_hit(self):
        docs = [
            Document(page_content="问题：电池电压怎么看？\n答案：请阅读电池电压表。"),
            Document(page_content="问题：电池容量怎么看？\n答案：可查看容量显示。"),
        ]
        search = HybridSearchEngine(
            None, DenseCandidates(docs), documents=docs, lexical_weight=0.1, final_k=1
        )
        best = search.search("电池容量怎么看")[0]
        self.assertEqual(best.page_content, docs[1].page_content)
        self.assertGreater(best.metadata["keyword_boost"], 0)

    def test_uploaded_qa_preserves_evidence_location_without_overwriting_source(self):
        doc = _json_qa_document(
            {
                "instruction": "示例问题",
                "output": "示例回答",
                "chapter": "告警",
                "page": 17,
                "url": "https://example.test/guide",
                "source": "untrusted",
            },
            source="manual.json",
            row_index=3,
        )
        self.assertEqual(doc.metadata["source"], "manual.json")
        self.assertEqual(doc.metadata["chapter"], "告警")
        self.assertEqual(doc.metadata["page"], 17)
        self.assertEqual(doc.metadata["url"], "https://example.test/guide")
