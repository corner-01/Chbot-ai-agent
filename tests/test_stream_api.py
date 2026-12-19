import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import fakeredis
from fastapi.testclient import TestClient
from test_agent_graph import RecordingModel, SupportCatalog

from app import service_api as api
from app.feedback_store import FeedbackStore


def events(response):
    return [
        (lines[0].removeprefix("event: "), json.loads(lines[1].removeprefix("data: ")))
        for block in response.text.strip().split("\n\n")
        if (lines := block.splitlines())
    ]


class StreamApiTests(unittest.TestCase):
    def test_streaming_openapi_declares_server_sent_events(self):
        paths = api.app.openapi()["paths"]
        for path in ("/v1/chat/stream", "/v1/stream", "/stream"):
            response = paths[path]["post"]["responses"]["200"]
            self.assertEqual(set(response["content"]), {"text/event-stream"})

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "CHBOT_MODE": "production",
                    "CHBOT_WEB_PASSWORD": "",
                    "CHBOT_EAGER_LOAD": "false",
                    "CHBOT_API_KEY": "test",
                    "CHBOT_FEEDBACK_ENABLED": "true",
                    "CHBOT_ENABLE_DEBUG": "false",
                    "CHBOT_MEMORY_DB_PATH": str(root / "memory.db"),
                    "CHBOT_HEARTBEAT_SECONDS": "0.02",
                    "CHBOT_MAX_SESSIONS": "1",
                },
            )
        )
        self.store = FeedbackStore(root / "feedback.db")
        self.catalog = SupportCatalog()
        self.model = RecordingModel()
        self.redis = fakeredis.FakeRedis(decode_responses=True)
        self.enterContext(patch.object(api, "feedback_store", self.store))
        self.enterContext(patch.object(api, "get_knowledge_retriever", return_value=self.catalog))
        self.enterContext(patch.object(api, "build_chat_model", return_value=self.model))
        self.enterContext(patch.object(api, "create_redis_client", return_value=self.redis))
        self.enterContext(patch.object(api, "runtime", api.ServiceRuntime()))
        self.client = self.enterContext(TestClient(api.app, headers={"X-API-Key": "test"}))
        self.data = {"query": "ITEM-A1 报错 E.20", "session_id": "demo"}

    def test_stream_events_reassemble_answer_and_share_feedback_request_id(self):
        response = self.client.post(
            "/v1/chat/stream", json=self.data, headers={"X-Request-ID": "trace-1"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/event-stream", response.headers["content-type"])
        frames = events(response)
        self.assertEqual(frames[0][0], "meta")
        self.assertEqual([name for name, _ in frames[-2:]], ["sources", "done"])
        self.assertEqual(
            "".join(data["delta"] for name, data in frames if name == "delta"),
            "请在示例手册中核对故障代码。",
        )
        self.assertEqual(frames[-2][1]["sources"], ["https://example.test/guide"])
        self.assertTrue(all(data["request_id"] == "trace-1" for _, data in frames))
        self.assertEqual(self.store.stats()["interactions_total"], 1)
        feedback = self.client.post("/v1/feedback", json={"request_id": "trace-1", "rating": "up"})
        self.assertEqual(feedback.status_code, 200)
        self.assertEqual(len(self.catalog.queries), 1)

    def test_stream_heartbeats_real_model_chunks_and_sanitized_failure(self):
        self.client.post("/chat", json={**self.data, "query": "以后请用英文回答"})
        stream = self.model.stream

        def slow(prompt):
            time.sleep(0.08)
            yield from stream(prompt)

        self.model.stream = slow
        frames = events(self.client.post("/stream", json=self.data))
        self.assertIn("heartbeat", [name for name, _ in frames])
        self.assertEqual(
            [data["delta"] for name, data in frames if name == "delta"],
            ["See the ", "example guide."],
        )

        def broken(_):
            raise TimeoutError("secret backend address")

        self.model.stream = broken
        response = self.client.post("/stream", json=self.data)
        frames = events(response)
        self.assertEqual(frames[-1][0], "error")
        self.assertNotIn("done", [name for name, _ in frames])
        self.assertNotIn("secret backend", response.text)
        self.assertEqual(self.store.stats()["interactions_total"], 2)

    def test_redis_outage_is_visible_and_does_not_fail_service_readiness(self):
        server = fakeredis.FakeServer()
        server.connected = False
        with patch.object(
            api, "create_redis_client", return_value=fakeredis.FakeRedis(server=server)
        ):
            reply = self.client.post("/chat", json=self.data)
        self.assertTrue(reply.json()["data"]["memory_warning"])
        self.assertTrue(reply.json()["data"]["sources"])
        self.assertEqual(self.client.get("/metrics").json()["data"]["memory_warnings"], 1)
        with (
            patch.dict(os.environ, {"CHBOT_REQUIRE_MILVUS": "false"}),
            patch.object(
                api, "provider_status", return_value={"provider": "ollama", "available": True}
            ),
        ):
            health = self.client.get("/health/ready")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(
            health.json()["checks"]["memory"], {"short_term": "local", "long_term": "sqlite"}
        )

    def test_stream_rejects_debug_or_missing_key_before_sending_headers(self):
        self.assertEqual(
            self.client.post("/stream", json={**self.data, "debug": True}).status_code, 403
        )
        self.assertEqual(
            self.client.post("/stream", json=self.data, headers={"X-API-Key": "bad"}).status_code,
            401,
        )

    def test_debug_describes_actual_retrieval_and_does_not_issue_second_query(self):
        with patch.dict(os.environ, {"CHBOT_ENABLE_DEBUG": "true"}):
            payload = self.client.post("/chat", json={**self.data, "debug": True}).json()
        self.assertEqual(payload["data"]["retrieval_debug"][0]["page"], 3)
        self.assertEqual(len(self.catalog.queries), 1)

    def test_multipart_image_uses_the_graph_and_returns_the_same_feedback_contract(self):
        self.enterContext(patch.dict(os.environ, {"CHBOT_VISION_ENABLED": "true"}))
        evidence = {
            "retrieval_allowed": True,
            "retrieval_query": "ITEM-A1 E.20 故障",
            "conflicts": [],
        }
        import httpx

        with patch(
            "app.agent.httpx.post",
            return_value=httpx.Response(
                200,
                request=httpx.Request("POST", "http://vision.test/v1/evidence"),
                json={"data": {"fusion": evidence}},
            ),
        ):
            result = self.client.post(
                "/v1/chat/image",
                data={"question": "故障是什么？", "session_id": "img"},
                files={"image": ("unit.png", b"image", "image/png")},
            )
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.json()["data"]["sources"])
        self.assertEqual(len(self.catalog.queries), 1)
        self.assertEqual(self.store.stats()["interactions_total"], 1)
        invalid = self.client.post(
            "/v1/chat/image", files={"image": ("bad.txt", b"a", "text/plain")}
        )
        self.assertEqual(invalid.status_code, 415)

    def test_anonymous_sessions_are_distinct_and_scope_is_reusable(self):
        first = self.client.post("/chat", json={"query": self.data["query"]}).json()
        other = self.client.post("/chat", json={"query": "它怎么处理？"}).json()
        self.assertNotEqual(first["session_id"], other["session_id"])
        self.assertFalse(other["data"]["sources"])
        resumed = self.client.post(
            "/v1/chat", json={"query": "它怎么处理？", "session_id": first["session_id"]}
        )
        self.assertTrue(resumed.json()["data"]["sources"])

    def test_explicit_identity_scopes_both_stores_and_shares_only_long_term_across_sessions(self):
        owned = {"X-User-ID": "alice"}
        self.client.post("/chat", json=self.data, headers=owned)
        question = {**self.data, "query": "之前那个故障怎么处理？"}
        other = self.client.post("/chat", json=question, headers={"X-User-ID": "bob"})
        self.assertFalse(other.json()["data"]["sources"])
        resumed = self.client.post("/chat", json={**question, "session_id": "new"}, headers=owned)
        self.assertTrue(resumed.json()["data"]["sources"])
        with patch.dict(os.environ, {"CHBOT_API_KEY": ""}):
            denied = self.client.post("/chat", json=question, headers=owned)
        self.assertEqual(denied.status_code, 403)
