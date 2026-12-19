import asyncio
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import fakeredis
from test_agent_graph import RecordingModel, SupportCatalog

from app import service_api as api
from memory.redis_history import RedisChatHistory


class ConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"CHBOT_MODE": "production"}))

    async def test_cached_chatbot_recovers_after_retriever_becomes_available(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                {
                    "CHBOT_REDIS_ENABLED": "false",
                    "CHBOT_MEMORY_DB_PATH": str(Path(tmp) / "memory.db"),
                },
            ),
            patch.object(api, "get_knowledge_retriever", side_effect=[None, SupportCatalog()]),
            patch.object(api, "build_chat_model", return_value=RecordingModel()),
        ):
            runtime = api.ServiceRuntime()
            payload = api.ChatRequest(query="ITEM-A1 告警 E.20", session_id="one")
            params = {"session": "one", "owner": "one", "request_id": "test"}
            first = await runtime.chat(payload, **params)
            self.assertEqual(first["error_code"], "RETRIEVER_UNAVAILABLE")
            await runtime.retrieve(payload.query)
            second = await runtime.chat(payload, **params)
            self.assertTrue(second["sources"])
            self.assertEqual(len(runtime._sessions["one"].redis_memory.messages), 4)
            await runtime.close()

    async def test_busy_session_stays_serialized_when_idle_cache_is_full(self):
        redis = fakeredis.FakeRedis(decode_responses=True)
        entered = threading.Event()
        release = threading.Event()
        catalog = SupportCatalog()
        lookup = catalog.invoke

        def blocking_query(query):
            if "首轮" in query:
                entered.set()
                if not release.wait(5):
                    raise TimeoutError("other session was blocked")
            return lookup(query)

        catalog.invoke = blocking_query
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                {
                    "CHBOT_MAX_SESSIONS": "1",
                    "CHBOT_MAX_CONCURRENCY": "3",
                    "CHBOT_MEMORY_DB_PATH": str(Path(tmp) / "memory.db"),
                },
            ),
            patch.object(api, "get_knowledge_retriever", return_value=catalog),
            patch.object(api, "build_chat_model", return_value=RecordingModel()),
            patch.object(api, "create_redis_client", return_value=redis),
        ):
            runtime = api.ServiceRuntime()

            async def send(session, question):
                return await runtime.chat(
                    api.ChatRequest(query=question, session_id=session),
                    session=session,
                    owner=session,
                    request_id=session + "-test",
                )

            try:
                first = asyncio.create_task(send("one", "首轮 ITEM-A1 告警 E.20"))
                self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                other = await asyncio.wait_for(send("two", "现在几点"), 3)
                self.assertIn("当前时间", other["output"])
                followup = asyncio.create_task(send("one", "它怎么处理？"))
                await asyncio.sleep(0)
                self.assertFalse(followup.done())
            finally:
                release.set()
            await first
            answer = await followup
            self.assertTrue(answer["sources"])
            self.assertEqual(
                [m.type for m in RedisChatHistory("one", client=redis).messages],
                ["human", "ai", "human", "ai"],
            )
            self.assertEqual(runtime.metrics()["active_sessions"], 1)
            await runtime.close()
