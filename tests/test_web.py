import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app import service_api as api
from app.feedback_store import FeedbackStore


def frames(response):
    assert response.status_code == 200, response.text
    return [
        (block.splitlines()[0][7:], json.loads(block.splitlines()[1][6:]))
        for block in response.text.strip().split("\n\n")
    ]


class WebTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        from local_fixture import corpus

        corpus(self, root)
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "CHBOT_MODE": "demo",
                    "CHBOT_API_KEY": "",
                    "CHBOT_WEB_PASSWORD": "",
                    "CHBOT_EAGER_LOAD": "true",
                    "CHBOT_FEEDBACK_ENABLED": "true",
                    "CHBOT_REDIS_ENABLED": "false",
                    "CHBOT_VISION_ENABLED": "false",
                    "CHBOT_MEMORY_DB_PATH": str(root / "memory.db"),
                },
            )
        )
        self.enterContext(patch.object(api, "feedback_store", FeedbackStore(root / "web.db")))
        self.enterContext(patch.object(api, "runtime", api.ServiceRuntime()))
        self.enterContext(
            patch.object(api, "build_chat_model", side_effect=AssertionError("No model in demo"))
        )
        self.enterContext(
            patch.object(
                api, "get_knowledge_retriever", side_effect=AssertionError("No Milvus in demo")
            )
        )
        self.client = self.enterContext(TestClient(api.app, headers={"X-Chbot-Client": "web"}))

    def boot(self, client=None, **data):
        result = (client or self.client).post("/api/bootstrap", json=data)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def ask(self, query, thread=None):
        data = {"query": query}
        if thread:
            data["thread_id"] = thread
        events = frames(self.client.post("/api/chat", data=data))
        self.assertEqual(events[0][0], "meta")
        self.assertEqual(events[-1][0], "done", events)
        meta = events[0][1]
        self.assertTrue(all(d["request_id"] == meta["request_id"] for _, d in events))
        return meta, "".join(d["delta"] for name, d in events if name == "delta"), events

    def test_workspace_upload_model_switch_and_isolation(self):
        self.boot()

        def upload(name, body):
            return self.client.post("/api/documents", files={"file": (name, body)})

        self.assertEqual(upload("../bad.txt", b"bad").status_code, 400)
        self.assertEqual(upload("bad.txt", b"x" * 131073).status_code, 413)
        self.assertEqual(upload("bad.json", b'{"some":"unknown"}').status_code, 400)
        r = upload("guide.md", "# 月光图书馆开放时间\n月光图书馆每周五下午三点开放。".encode())
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(upload("guide.md", b"another file").status_code, 409)
        query = "月光图书馆开放时间是什么？"
        meta, answer, _ = self.ask(query)
        self.assertIn("三点", answer)
        self.assertEqual(self.client.get("/api/documents").json()["files"], ["guide.md"])
        cloud = {
            "provider": "openai",
            "model": "test",
            "base": "https://api.openai.com/v1",
            "key": "sample_secret",
            "consent": True,
        }
        with (
            patch.dict(os.environ, {"CHBOT_WEB_API_BASES": cloud["base"]}),
            patch("app.workspace.request_model") as mock,
        ):
            self.assertEqual(
                self.client.put("/api/model", json={**cloud, "consent": False}).status_code, 400
            )
            self.assertEqual(
                self.client.put(
                    "/api/model", json={**cloud, "base": "http://127.0.0.1"}
                ).status_code,
                400,
            )
            mock.assert_not_called()
            mock.return_value = {"choices": [{"message": {"content": "模型回答示例"}}]}
            self.assertEqual(self.client.post("/api/model/test", json=cloud).status_code, 200)
            self.assertNotIn("月光", str(mock.call_args))
            self.assertEqual(self.client.get("/api/model").json()["provider"], "local")
            saved = self.client.put("/api/model", json=cloud)
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertNotIn(cloud["key"], saved.text)
            self.assertEqual(self.ask(query, meta["session_id"])[1], "模型回答示例")
            self.assertIn("三点", str(mock.call_args))
            self.assertEqual(
                mock.call_args.kwargs["headers"]["Authorization"], "Bearer sample_secret"
            )
            other = TestClient(api.app, headers={"X-Chbot-Client": "web"})
            self.boot(other)
            self.assertEqual(other.get("/api/documents").json()["files"], [])
            self.assertEqual(other.get("/api/model").json()["provider"], "local")
            self.assertEqual(other.delete("/api/documents?name=guide.md").status_code, 404)
            opts = {"provider": "ollama", "model": "local-model"}
            mock.return_value = {"models": []}
            self.assertEqual(self.client.put("/api/model", json=opts).status_code, 400)
            self.assertEqual(self.client.get("/api/model").json()["provider"], "openai")
            mock.side_effect = [
                {"models": [{"name": "local-model"}]},
                {"message": {"content": "ok"}},
                {"message": {"content": "本地模型回答"}},
            ]
            self.assertEqual(self.client.put("/api/model", json=opts).status_code, 200)
            self.assertEqual(self.ask(query)[1], "本地模型回答")
            self.assertEqual(mock.call_args.kwargs["headers"], {})
            self.assertEqual(
                self.client.put("/api/model", json={"provider": "local"}).status_code, 200
            )
            self.assertIn("三点", self.ask(query)[1])
        self.assertEqual(self.client.delete("/api/documents?name=guide.md").json()["files"], [])

    def test_brand_and_demo_do_not_require_model_or_private_data(self):
        boot = self.boot()
        self.assertEqual(boot["mode"], "demo")
        self.assertEqual(boot["threads"], [])
        self.assertFalse(boot["vision"])
        self.assertEqual(self.client.get("/health/live").json()["service"], "chbot")
        ready = self.client.get("/health/ready")
        self.assertEqual(ready.status_code, 200, ready.text)
        status = self.client.get("/api/status").json()
        self.assertEqual(status["backend"], "local-hybrid")
        self.assertEqual(status["memory"]["long_term"], "sqlite")
        self.assertEqual(boot["suggestions"], [])

    def test_web_stream_history_rating_rename_and_delete(self):
        self.boot()
        meta, answer, events = self.ask("ITEM-A1 出现 E.20 怎么处理？")
        thread, rid = meta["session_id"], meta["request_id"]
        self.assertIn("E.20", answer)
        self.assertTrue(events[-2][1]["citations"][0]["chapter"])
        self.assertEqual(self.boot()["threads"][0]["id"], thread)
        url = "/api/threads/" + thread
        feedback = self.client.post("/api/feedback", json={"request_id": rid, "rating": "up"})
        self.assertEqual(feedback.status_code, 200, feedback.text)
        record = self.client.get(url).json()["turns"][0]
        self.assertEqual(record["response"], answer)
        self.assertEqual(record["rating"], "up")
        self.assertEqual(self.client.get("/v1/feedback/stats").json()["data"]["up_count"], 1)
        self.assertEqual(self.client.get("/v1/feedback/export").status_code, 403)
        self.assertEqual(self.client.patch(url, json={"title": " 告警处理 "}).status_code, 200)
        self.assertEqual(self.boot()["threads"][0]["title"], "告警处理")
        self.assertIn("E.20", self.ask("它怎么处理？", thread)[1])
        self.assertEqual(len(self.client.get(url).json()["turns"]), 2)
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.boot()["threads"], [])
        self.assertEqual(api.feedback_store.stats()["interactions_total"], 0)
        self.assertFalse(api.runtime._sessions)

    def test_browser_owner_isolates_transcripts_feedback_and_memory(self):
        self.boot()
        meta, _, _ = self.ask("ITEM-A1 告警 E.20")
        thread, rid = meta["session_id"], meta["request_id"]
        other = TestClient(api.app, headers={"X-Chbot-Client": "web"})
        self.addCleanup(other.close)
        self.assertEqual(self.boot(other)["threads"], [])
        url = "/api/threads/" + thread
        self.assertEqual(other.get(url).status_code, 404)
        self.assertEqual(other.delete(url).status_code, 404)
        self.assertEqual(other.patch(url, json={"title": "x"}).status_code, 404)
        self.assertEqual(
            other.post("/api/chat", data={"query": "你好", "thread_id": thread}).status_code, 404
        )
        vote = {"request_id": rid, "rating": "down"}
        self.assertEqual(other.post("/api/feedback", json=vote).status_code, 404)
        self.assertEqual(other.post("/v1/feedback", json=vote).status_code, 404)
        self.assertEqual(other.get("/api/memory").json()["summaries"], [])
        self.assertEqual(len(self.client.get(url).json()["turns"]), 1)

    def test_confirmed_preferences_and_summary_apply_to_new_threads_and_can_be_removed(self):
        self.boot()
        self.ask("ITEM-A1 故障 E.20")
        record = self.client.get("/api/memory").json()["summaries"][0]
        self.assertEqual(record["model"], "ITEM-A1")
        self.assertEqual(record["fault_codes"], ["E.20"])
        self.assertIn("E.20", self.ask("上次的故障怎么处理？")[1])
        prefs = {"language": "英文", "style": "简洁"}
        saved = self.client.put("/api/memory/preferences", json=prefs)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(self.client.get("/api/memory").json()["preferences"], prefs)
        self.assertIn("alarm", self.ask("ITEM-A1 故障 E.20")[1].lower())
        self.assertEqual(
            self.client.put("/api/memory/preferences", json={"language": "任意指令"}).status_code,
            422,
        )
        self.assertEqual(self.client.delete("/api/memory/" + record["id"]).status_code, 200)
        self.assertEqual(self.client.get("/api/memory").json()["summaries"], [])
        self.assertNotIn("E.20", self.ask("上次的故障怎么处理？")[1])

    def test_real_search_with_exact_identity_guards_and_no_arbitrary_content(self):
        self.boot()
        docs = self.client.get("/api/knowledge").json()["items"]
        self.assertEqual(len(docs), 1)
        hit = self.client.get("/api/knowledge", params={"q": "ITEM-A1 E20"}).json()["items"]
        self.assertEqual(len(hit), 1)
        self.assertIn("E.20", hit[0]["content"])
        self.assertEqual(
            self.client.get("/api/knowledge", params={"q": "ITEM-A99 E20"}).json()["items"], []
        )
        self.assertTrue(self.ask("ITEM-A99 告警 E20")[2][-1][1]["handoff"])
        for question in self.boot()["suggestions"]:
            with self.subTest(prompt=question):
                self.assertTrue(self.ask(question["query"])[2][-2][1]["citations"])

    def test_disabled_image_service_does_not_receive_api_or_web_uploads(self):
        self.boot()
        with patch("app.agent.httpx.post") as upstream:
            for url in ("/v1/chat/image", "/api/chat"):
                data = {"query": "请识别图片"}
                files = {"image": ("sample.png", b"private-image", "image/png")}
                self.assertEqual(self.client.post(url, data=data, files=files).status_code, 409)
            upstream.assert_not_called()
        self.assertFalse(self.boot()["threads"])

    def test_web_image_limit_and_evidence_do_not_expose_or_memorize_the_upload(self):
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "CHBOT_VISION_ENABLED": "true",
                    "VISION_MAX_IMAGE_MIB": "1",
                    "VISION_API_BASE_URL": "http://vision.test",
                },
            )
        )
        boot = self.boot()
        self.assertTrue(boot["vision"])
        self.assertEqual(boot["image_max_mib"], 1)
        evidence = {
            "retrieval_allowed": True,
            "retrieval_query": "ITEM-A1 E.20 故障",
            "conflicts": [],
        }
        reply = httpx.Response(
            200,
            request=httpx.Request("POST", "http://vision.test/v1/evidence"),
            json={"data": {"fusion": evidence}},
        )
        data = {"query": "分析一下图片中的故障"}
        with patch("app.agent.httpx.post", return_value=reply) as upstream:
            too_big = self.client.post(
                "/api/chat",
                data=data,
                files={"image": ("large.png", b"x" * (1024 * 1024 + 1), "image/png")},
            )
            self.assertEqual(too_big.status_code, 413)
            upstream.assert_not_called()
            result = self.client.post(
                "/api/chat",
                data=data,
                files={"image": ("private-label.png", b"private-image", "image/png")},
            )
            events = frames(result)
            upstream.assert_called_once()
        self.assertEqual(events[-1][0], "done")
        self.assertIn("E.20", result.text)
        saved = self.client.get("/api/threads/" + events[0][1]["session_id"])
        self.assertTrue(saved.json()["turns"][0]["has_image"])
        for response in (result, saved):
            self.assertNotIn("private-image", response.text)
            self.assertNotIn("private-label", response.text)
        self.assertEqual(self.client.get("/api/memory").json()["summaries"], [])

    def test_feedback_can_be_disabled_independently_of_history(self):
        with patch.dict(os.environ, {"CHBOT_FEEDBACK_ENABLED": "false"}):
            self.assertFalse(self.boot()["feedback"])
            meta, _, _ = self.ask("你好")
            vote = {"request_id": meta["request_id"], "rating": "up"}
            self.assertEqual(self.client.post("/api/feedback", json=vote).status_code, 403)
            self.assertEqual(len(self.boot()["threads"]), 1)
            self.assertEqual(self.client.post("/v1/chat", json={"query": "你好"}).status_code, 200)
            self.assertEqual(api.feedback_store.stats()["interactions_total"], 1)

    def test_api_key_cannot_be_bypassed_through_web_routes(self):
        self.assertEqual(self.client.get("/api/memory").status_code, 401)
        with patch.dict(os.environ, {"CHBOT_API_KEY": "admin"}):
            self.assertEqual(self.client.post("/api/bootstrap", json={}).status_code, 403)
            os.environ["CHBOT_WEB_PASSWORD"] = "private-web"
            self.assertEqual(
                self.client.post("/api/bootstrap", json={"password": "admin"}).status_code, 401
            )
            boot = self.boot(password="private-web")
            self.assertNotIn("private-web", json.dumps(boot))
            self.assertNotIn("admin", json.dumps(boot))
            self.assertEqual(self.client.get("/api/memory").status_code, 200)
            os.environ["CHBOT_WEB_PASSWORD"] = "rotated"
            self.assertEqual(self.client.get("/api/memory").status_code, 401)

    def test_web_only_password_disables_unauthenticated_service_clients(self):
        with patch.dict(os.environ, {"CHBOT_WEB_PASSWORD": "protected"}):
            self.assertEqual(self.client.post("/api/bootstrap", json={}).status_code, 401)
            self.boot(password="protected")
            self.assertIn("E.20", self.ask("ITEM-A1 告警 E.20")[1])
            self.assertEqual(self.client.post("/v1/chat", json={"query": "你好"}).status_code, 403)
            self.assertEqual(self.client.get("/v1/metrics").status_code, 403)
            self.assertEqual(self.client.get("/health/live").status_code, 200)

    def test_invalid_origins_cannot_start_a_browser_session(self):
        for origin in (
            "https://[",
            "null",
            "ftp://testserver",
            "http://testserver/path",
            "https://testserver",
            "http://testserver:invalid",
        ):
            with self.subTest(origin=origin):
                result = self.client.post("/api/bootstrap", json={}, headers={"Origin": origin})
                self.assertEqual(result.status_code, 403)
                self.assertNotIn("set-cookie", result.headers)
        self.assertEqual(
            self.client.post(
                "/api/bootstrap", json={}, headers={"Origin": "http://testserver"}
            ).status_code,
            200,
        )

    def test_cross_site_writes_and_invalid_requests_are_rejected(self):
        self.boot()
        self.assertEqual(
            self.client.post(
                "/api/chat", headers={"Origin": "https://other.test"}, data={"query": "你好"}
            ).status_code,
            403,
        )
        self.assertEqual(self.client.post("/api/chat", data={"query": "   "}).status_code, 422)
        self.assertEqual(
            self.client.post(
                "/api/chat",
                data={"query": "分析图片"},
                files={"image": ("a.jpg", b"image", "image/jpeg")},
            ).status_code,
            409,
        )
        self.assertEqual(self.boot()["threads"], [])
