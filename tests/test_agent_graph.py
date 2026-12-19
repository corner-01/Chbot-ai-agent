import tempfile
import unittest
import unittest.mock
from pathlib import Path

import fakeredis
from langchain_core.documents import Document
from langchain_core.messages import AIMessageChunk

from app.api import Chatbot
from memory.long_term import LongTermMemory
from memory.redis_history import RedisChatHistory


class SupportCatalog:
    active_backend = "fixture"

    def __init__(self):
        self.queries = []

    def invoke(self, query):
        self.queries.append(query)
        if "ITEM-A1" not in query or "E.20" not in query:
            return []
        return [
            Document(
                page_content="问题：ITEM-A1 告警 E.20\n答案：请在示例手册中核对故障代码。 https://example.test/guide",
                metadata={
                    "source": "sample.txt",
                    "page": 3,
                    "chapter": "示例",
                    "reranker_score": 0.91,
                },
            )
        ]


class RecordingModel:
    def __init__(self):
        self.prompts = []

    def stream(self, prompt):
        self.prompts.append(str(prompt))
        yield AIMessageChunk(content="See the ")
        yield AIMessageChunk(content="example guide.")


class AgentGraphTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.db = Path(self.directory.name) / "memory.db"
        self.redis = fakeredis.FakeRedis(decode_responses=True)
        self.catalog = SupportCatalog()
        self.model = RecordingModel()

    def bot(self, session="session-a", **kwargs):
        return Chatbot(
            session_id=session,
            history=RedisChatHistory(session, client=self.redis),
            long_term=LongTermMemory(self.db),
            retriever=self.catalog,
            model=self.model,
            **kwargs,
        )

    def test_graph_uses_real_evidence_once_and_does_not_carry_it_into_next_turn(self):
        bot = self.bot()
        answer = bot.run("ITEM-A1 告警 E.20")
        self.assertEqual(answer["output"], "请在示例手册中核对故障代码。")
        self.assertEqual(answer["sources"], ["https://example.test/guide"])
        self.assertEqual(answer["citations"][0]["page"], 3)
        self.assertEqual(len(self.catalog.queries), 1)
        self.assertEqual(len(bot.redis_memory.messages), 2)
        missing = bot.run("ITEM-X9 告警 E.20")
        self.assertFalse(missing["sources"])
        self.assertEqual(missing["error_code"], "NO_EVIDENCE")
        self.assertNotIn("ITEM-A1", self.catalog.queries[-1])
        self.assertFalse(self.model.prompts)

    def test_followup_uses_recent_history_then_persisted_summary_after_restart(self):
        first = self.bot()
        first.run("ITEM-A1 报错 E.20")
        self.assertTrue(self.bot().run("它怎么处理？")["sources"])
        self.assertIn("ITEM-A1", self.catalog.queries[-1])
        self.assertIn("E.20", self.catalog.queries[-1])
        first.redis_memory.clear_session()
        self.assertTrue(self.bot().run("上次那个故障怎么处理？")["sources"])
        other = self.bot("session-b").run("上次那个故障怎么处理？")
        self.assertFalse(other["sources"])
        self.assertNotIn("ITEM-A1", other["output"])

    def test_unresolved_reference_does_not_search_for_an_arbitrary_fault(self):
        bot = self.bot()
        result = bot.run("上次那个故障怎么处理？")
        self.assertFalse(self.catalog.queries)
        self.assertIn("上下文", result["output"])
        self.assertFalse(result["sources"])
        self.assertTrue(bot.run("这台 ITEM-A1 出现 E.20 怎么处理？")["sources"])
        bot.run("ITEM-Z9 故障 E.45")
        before = len(self.catalog.queries)
        self.assertFalse(bot.run("刚才那个故障呢？")["sources"])
        self.assertEqual(len(self.catalog.queries), before)

    def test_preference_changes_generation_and_does_not_escape_owner(self):
        first = self.bot()
        first.run("以后请用英文回答")
        first.redis_memory.clear_session()
        self.assertEqual(self.bot().run("ITEM-A1 报错 E.20")["output"], "See the example guide.")
        self.assertIn("英文", self.model.prompts[-1])
        self.assertEqual(
            self.bot("other").run("ITEM-A1 报错 E.20")["output"], "请在示例手册中核对故障代码。"
        )

    def test_hazard_has_priority_over_tools_and_never_enters_long_term(self):
        bot = self.bot()
        response = bot.run("帮我搜索，ITEM-A1 报错 E.20，电池在冒烟")
        self.assertTrue(response["handoff"])
        self.assertIn("人工", response["output"])
        self.assertFalse(self.catalog.queries)
        self.assertFalse(self.model.prompts)
        self.assertFalse(self.bot().run("上次的故障呢？")["sources"])

    def test_unresolved_product_followup_never_calls_a_public_search_tool(self):
        with unittest.mock.patch("app.agent.run_tool", return_value="external") as tool:
            answer = self.bot().run("帮我搜索上次那个故障")
        tool.assert_not_called()
        self.assertIn("上下文", answer["output"])
        self.assertFalse(self.catalog.queries)

    def test_clock_query_does_not_resolve_it_as_a_device_pronoun(self):
        bot = self.bot()
        bot.run("ITEM-A1 故障 E.20")
        self.assertIn("当前时间", bot.run("What time is it?")["output"])
        self.assertEqual(len(self.catalog.queries), 1)

    def test_tools_run_without_retrieval_or_text_parsing_by_a_model(self):
        result = self.bot().run("帮我计算 6 * (2 + 3)")
        self.assertIn("30", result["output"])
        self.assertFalse(self.model.prompts)
        self.assertFalse(self.catalog.queries)

    def test_image_evidence_is_checked_then_retrieved_once_without_storing_the_image(self):
        def extract(image, question):
            self.assertEqual(image, (b"private-image", "image/png"))
            return {
                "retrieval_allowed": True,
                "retrieval_query": question + " ITEM-A1 E.20",
                "conflicts": [],
            }

        bot = self.bot(vision=extract)
        result = bot.run("图上的故障是什么？", image=(b"private-image", "image/png"))
        self.assertTrue(result["sources"])
        self.assertEqual(len(self.catalog.queries), 1)
        self.assertNotIn("private-image", str(bot.redis_memory.messages))

    def test_image_must_match_the_retrieved_manual_even_if_retriever_falls_back(self):
        def extract(*_):
            return {"retrieval_allowed": True, "retrieval_query": "ITEM-A1 E.20", "conflicts": []}

        self.catalog.invoke = lambda _: [
            Document(page_content="问题：ITEM-A2 E.20\n答案：其他型号的说明")
        ]
        result = self.bot(vision=extract).run("故障是什么", image=(b"photo", "image/jpeg"))
        self.assertEqual(result["error_code"], "IMAGE_UNVERIFIED")
        self.assertFalse(result["sources"])
        self.assertFalse(self.model.prompts)

    def test_standalone_vision_service_cannot_seed_user_facts(self):
        bot = self.bot()
        result = bot.run(
            "question=故障是什么 | image_type=lcd | product_model=ITEM-A1 | fault_codes=E.20"
        )
        self.assertTrue(result["sources"])
        self.assertFalse(bot.context.memory.recall(bot.context.owner, "上次故障呢？").summaries)

    def test_conflicting_image_evidence_does_not_trigger_retrieval(self):
        def extract(*_):
            return {
                "retrieval_allowed": True,
                "retrieval_query": "ITEM-A1 E.20",
                "conflicts": ["model mismatch"],
            }

        result = self.bot(vision=extract).run("故障是什么", image=(b"photo", "image/jpeg"))
        self.assertTrue(result["handoff"])
        self.assertFalse(self.catalog.queries)

    def test_followup_reuses_verified_topic_without_device_but_never_replays_prior_text(self):
        def lookup(query):
            self.catalog.queries.append(query)
            return [
                Document(
                    page_content="问题：如何设置负电价限制馈网？\n答案：请在示例说明中核对相关功能。"
                )
            ]

        from unittest.mock import patch

        self.enterContext(patch.dict("os.environ", {"CHBOT_MEMORY_TOPICS": "负电价"}))
        self.catalog.invoke = lookup
        bot = self.bot()
        bot.run("怎么设置负电价限制馈网？备注中的内容不应发送给下一轮。")
        bot.run("具体步骤呢？")
        self.assertEqual(len(self.catalog.queries), 2)
        self.assertIn("负电价", self.catalog.queries[1])
        self.assertNotIn("备注", self.catalog.queries[1])
        self.assertFalse(bot.context.memory.recall(bot.context.owner, "负电价").summaries)

    def test_new_fault_code_replaces_old_one_while_retaining_explicit_device(self):
        bot = self.bot()
        bot.run("我的 ITEM-A1 报错 E.20")
        bot.run("那 E.21 呢？")
        self.assertIn("ITEM-A1", self.catalog.queries[-1])
        self.assertIn("E.21", self.catalog.queries[-1])
        self.assertNotIn("E.20", self.catalog.queries[-1])

    def test_model_refusal_and_weak_hits_do_not_seed_support_memory(self):
        bot = self.bot()
        self.catalog.invoke = lambda _: [Document(page_content="ITEM-A1 故障 E.20 信息不完整")]
        self.model.stream = lambda _: [AIMessageChunk(content="知识库中暂未收录此信息。")]
        result = bot.run("ITEM-A1 故障 E.20")
        self.assertTrue(result["handoff"])
        self.assertFalse(bot.context.memory.recall(bot.context.owner, "故障 E.20").summaries)
        self.catalog.invoke = lambda _: [
            Document(
                page_content="ITEM-A1 故障 E.20\n答案：请在示例文档核对具体故障。",
                metadata={"reranker_score": 0.02},
            )
        ]
        bot.run("ITEM-A1 故障 E.20")
        self.assertFalse(bot.context.memory.recall(bot.context.owner, "故障 E.20").summaries)
        self.assertNotIn(
            "ITEM-A1", bot.redis_memory.messages[-1].additional_kwargs.get("support_context", "")
        )

    def test_single_turn_instruction_overrides_but_does_not_change_saved_preference(self):
        bot = self.bot()
        bot.run("以后请用英文回答")
        now = bot.run("ITEM-A1 故障 E.20，这次请用中文回答")
        self.assertIn("示例手册", now["output"])
        self.assertIn("example guide", bot.run("ITEM-A1 故障 E.20")["output"])

    def test_missing_optional_evaluation_packages_do_not_discard_the_answer(self):
        with unittest.mock.patch.dict("sys.modules", {"datasets": None}):
            result = self.bot().run("ITEM-A1 报错 E.20", evaluate_ragas=True)
        self.assertIn("示例手册", result["output"])
        self.assertIn("error", result["ragas"])

    def test_database_outage_does_not_drop_a_grounded_answer_or_claim_success(self):
        bot = self.bot()
        self.db.mkdir()
        self.assertTrue(bot.run("ITEM-A1 报错 E.20")["sources"])
        result = bot.run("请记住我喜欢简洁回答")
        self.assertEqual(result["error_code"], "MEMORY_UNAVAILABLE")
        self.assertNotIn("已记住", result["output"])

    def test_model_failure_after_partial_output_never_persists_a_partial_reply(self):
        def broken_stream(_):
            yield AIMessageChunk(content="partial")
            raise TimeoutError("provider secret")

        self.model.stream = broken_stream
        bot = self.bot()
        bot.run("以后用英文回答")
        with self.assertRaises(TimeoutError):
            bot.run("ITEM-A1 告警 E.20")
        self.assertEqual(len(bot.redis_memory.messages), 2)
