import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from langchain_core.documents import Document

from app.answers import retrieval_debug_payload, source_references
from app.demo import Handbook
from rag.hybrid_search import HybridSearchEngine, LocalCPUReranker
from rag.identifiers import extract_fault_codes, extract_models
from rag.knowledge_retriever import _load_knowledge_corpus


def doc(text, record="x", **meta):
    return Document(
        page_content=text, metadata={"source": "guide.json", "record_id": record, **meta}
    )


class HybridEvidenceTests(unittest.TestCase):
    def engine(self, chunks, parents=None, *, dense=None, **opts):
        if dense is None:
            dense = Mock()
            dense.invoke.return_value = chunks
        return HybridSearchEngine(None, dense, documents=chunks, parent_documents=parents, **opts)

    def test_normalization_preserves_significant_zero_and_rejects_unknown_families(self):
        for form in ("ITEM_A1", "item-A1", "ＩＴＥＭ－Ａ１", "ITEM – A1"):
            self.assertEqual(extract_models(form), ("ITEM-A1",))
        self.assertEqual(extract_fault_codes("Ｅ．０２１ E 021  E - 021"), {"E.021"})
        self.assertNotEqual(extract_fault_codes("E21"), extract_fault_codes("E021"))
        e = self.engine([doc("问题：ITEM-A1 E.021 告警\n答案：只适用于通信测试。")])
        self.assertFalse(e.search("未知型号 ZXQ-901 条目 E.021 告警"))
        self.assertFalse(e.search("item-A10 条目 E021 告警"))
        self.assertFalse(e.search("ITEM-A1 条目 E21"))
        self.assertTrue(e.search("item-A1 条目 E 021"))

    def test_identifiers_in_separate_chunks_of_one_qa_are_not_lost(self):
        parent = doc(
            "Question: ITEM-A1 的运行记录是什么？\nAnswer: 设备监控示例。\n故障 E.20 是测试告警。",
            chapter="监控",
            page=12,
            url="https://example.test/guide#p12",
        )
        child = doc("故障 E.20 是测试告警。", start_index=parent.page_content.index("故障"))
        e = self.engine([child], {"x": parent})
        matches = e.search("ITEM-A1 故障 E20")
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].page_content, parent.page_content)
        _, citations = source_references(matches)
        self.assertEqual(citations[0]["page"], 12)
        self.assertEqual(citations[0]["chapter"], "监控")
        self.assertEqual(citations[0]["url"], "https://example.test/guide#p12")
        self.assertFalse(e.search("ITEM-A2 故障 E.20"))

    def test_never_join_different_devices_or_recover_unrelated_manual_sections(self):
        mixed = doc("ITEM-A1 故障 E.20 数据断开。\nITEM-A2 故障 E.21 数据延迟。")
        e = self.engine([mixed], {"x": mixed})
        self.assertFalse(e.search("ITEM-A1 故障 E.21"))
        matches = e.search("ITEM-A1 故障 E.20")
        self.assertIn("E.20", matches[0].page_content)
        self.assertNotIn("ITEM-A2", matches[0].page_content)

    def test_markdown_sections_are_parents_and_keep_chapter_and_url(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "manual.md").write_text(
                "# 设备手册\n## ITEM-A1 通信告警\nE.20 监控端未收到数据。\nhttps://example.test/a1\n"
                "## ITEM-A2 通信告警\nE.21 监控端数据延迟。\nhttps://example.test/a2",
                encoding="utf-8",
            )
            chunks, parents = _load_knowledge_corpus(root)
        self.assertEqual(len(parents), 2)
        e = self.engine(chunks, parents)
        matches = e.search("ITEM-A1 E.20 告警")
        links, citations = source_references(matches)
        self.assertEqual(links, ["https://example.test/a1"])
        self.assertIn("ITEM-A1", citations[0]["chapter"])
        self.assertFalse(e.search("ITEM-A1 E.21"))

    def test_explain_weighted_rrf_exact_match_and_scoped_chunk_keys(self):
        first = doc("问题：ITEM-A1 故障 E.020\n答案：示例通信告警。", record="a")
        second = doc("问题：其他条目\n答案：状态。", record="b")
        e = self.engine([second, first], rrf_k=80, dense_weight=0.5, lexical_weight=1.5)
        hit = e.search("item_a1 故障 E020")[0]
        debug = retrieval_debug_payload([hit])[0]
        self.assertEqual((debug["dense_rank"], debug["bm25_rank"]), (2, 1))
        self.assertAlmostEqual(debug["rrf_score"], 0.5 / 82 + 1.5 / 81)
        self.assertTrue(debug["exact_match"])
        self.assertGreater(debug["hybrid_score"], debug["rrf_score"])
        self.assertGreater(debug["bm25_score"], 0)
        self.assertNotEqual(
            e._document_key(doc("相同的文字", "a")), e._document_key(doc("相同的文字", "b"))
        )

    def test_no_stale_cross_version_parent_substitution_or_duplicate_rrf_votes(self):
        old = doc("问题：ITEM-A1 告警 E20\n答案：旧资料。")
        new = doc("问题：ITEM-A2 告警 E21\n答案：替换后的资料。")
        e = self.engine([old], {"x": new})
        self.assertEqual(e.search("ITEM-A1 E20"), [])
        dup = self.engine([old, old], rrf_k=80)
        self.assertAlmostEqual(dup.search("ITEM-A1 E20")[0].metadata["rrf_score"], 2 / 81)

    def test_milvus_query_outage_falls_back_to_bm25_without_poisoning_cache(self):
        record = doc("问题：ITEM-A1 故障 E.20\n答案：通信示例。")
        dense = Mock()
        dense.invoke.side_effect = [TimeoutError("down"), [record]]
        e = self.engine([record], dense=dense)
        first = e.search("ITEM-A1 E20")
        self.assertEqual(first[0].metadata["retrieval_mode"], "bm25-fallback")
        second = e.search("ITEM-A1 E20")
        self.assertEqual(second[0].metadata["retrieval_mode"], "hybrid")
        self.assertEqual(dense.invoke.call_count, 2)
        dense.invoke.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.engine([], dense=dense).search("ITEM-A1 E20")

    def test_demo_uses_the_shared_hybrid_ranking_path(self):
        import tempfile
        from pathlib import Path

        from local_fixture import corpus

        corpus(self, Path(self.enterContext(tempfile.TemporaryDirectory())))
        book = Handbook()
        hit = book.invoke("ITEM-A1 故障 E20")[0]
        self.assertEqual(hit.metadata["retrieval_mode"], "hybrid")
        self.assertIn("dense_rank", hit.metadata)
        self.assertIn("bm25_rank", hit.metadata)
        self.assertEqual(book.invoke("ITEM-A2 故障 E20"), [])
        self.assertFalse(book.invoke("ZXQ-901 条目 E20"))

    def test_oversized_qa_recovers_bounded_context_near_middle(self):
        record = doc(
            "问题：ITEM-A1 故障 E.20\n答案："
            + "前文" * 150
            + "命中信息和证据内容。后面是操作条件。"
            + "结尾" * 120
        )
        idx = record.page_content.index("命中")
        c = doc("命中信息和证据内容。", start_index=idx)
        e = self.engine([c], {"x": record}, parent_full_max_chars=110)
        output = e.search("ITEM-A1 E20 命中信息")[0]
        self.assertLessEqual(len(output.page_content), 110)
        self.assertIn("操作条件", output.page_content)
        self.assertIn("ITEM-A1", output.page_content)
        self.assertTrue(output.metadata["parent_windowed"])

    def test_subject_guards_are_configurable(self):
        from unittest.mock import patch

        engine = self.engine([doc("ITEM-A1 text", "a")])
        with patch.dict("os.environ", {"CHBOT_MEMORY_TOPICS": "subject"}):
            self.assertFalse(engine.search("ITEM-A1 subject"))

    def test_generic_topic_guard(self):
        from unittest.mock import patch

        engine = self.engine([doc("text A", "a"), doc("text ABC", "b")])
        with patch.dict("os.environ", {"CHBOT_MEMORY_TOPICS": "ABC"}):
            self.assertEqual(engine.search("text ABC")[0].metadata["record_id"], "b")

    def test_scope_rejects_unrelated_child_from_a_different_model(self):
        parent = doc("ITEM-A1 故障 E.20 数据缺失。\nITEM-A2 故障 E.21 发生延迟。")
        child = doc("ITEM-A2 故障 E.21 发生延迟。")
        self.assertFalse(self.engine([child], {"x": parent}).search("ITEM-A1 故障 E20"))

    def test_reranker_sees_question_and_answer_evidence_without_persisting_extra_text(self):
        parent = doc("Question: 任务计划\nAnswer: 前言很长。\n按星期选择目标进度和时段。")
        child = doc("按星期选择目标进度和时段。")
        engine = self.engine([child], {"x": parent})
        engine.reranker = LocalCPUReranker("offline")
        model = Mock()
        engine.reranker._model = model
        model.predict.return_value = [0.92]
        hit = engine.search("任务目标进度在哪里？")[0]
        pair = model.predict.call_args.args[0][0]
        self.assertIn("任务计划", pair[1])
        self.assertIn("目标进度", pair[1])
        self.assertIn("目标进度", LocalCPUReranker._comparison_text(parent))
        self.assertEqual(hit.metadata["reranker_score"], 0.92)
        self.assertNotIn("目标进度", repr(hit.metadata))

    def test_deleted_source_and_removed_location_are_not_served_from_stale_vectors(self):
        old = doc("问题：ITEM-A1 告警 E20\n答案：这一条已删除。", "a", url="https://removed.test")
        current = doc("问题：ITEM-A2 告警 E21\n答案：仍在使用的记录。", "b")
        dense = Mock()
        dense.invoke.return_value = [old]
        search = self.engine([current], {"b": current}, dense=dense)
        self.assertFalse(search.search("ITEM-A1 E20"))
        empty = self.engine([], {}, dense=dense)
        self.assertFalse(empty.search("ITEM-A1 E20"))
        previous = doc(current.page_content, "b", url="https://removed.test", page=99)
        dense.invoke.return_value = [previous]
        hit = search.search("ITEM-A2 E21")[0]
        self.assertNotIn("url", hit.metadata)
        self.assertNotIn("page", hit.metadata)

    def test_code_without_model_cannot_choose_between_distinct_products(self):
        rows = [
            doc("ITEM-A1 告警 E.20 表示一种状态。", "a"),
            doc("ITEM-A2 告警 E.20 表示另一种状态。", "b"),
        ]
        search = self.engine(rows)
        self.assertFalse(search.search("告警 E20 该怎么办？"))
        self.assertIn("ITEM-A1", search.search("ITEM-A1 告警 E20")[0].page_content)
        self.assertTrue(self.engine(rows[:1]).search("告警 E20"))
