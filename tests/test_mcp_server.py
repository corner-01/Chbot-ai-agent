import json
import unittest

import httpx

from integrations.mcp_server import create_server


class MCPServerTests(unittest.IsolatedAsyncioTestCase):
    async def call(self, handler, tool, **arguments):
        async with httpx.AsyncClient(
            base_url="http://api.test", transport=httpx.MockTransport(handler)
        ) as client:
            server = create_server(client)
            result = await server.call_tool(tool, arguments)
            return json.loads(result[0].text)

    async def test_retrieve_has_one_bounded_retry_and_preserves_sources(self):
        calls = []

        def handler(request):
            calls.append((request.url.path, json.loads(request.content)))
            if len(calls) == 1:
                raise httpx.ReadTimeout("slow")
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "request_id": "r1",
                    "data": {
                        "retrieval_debug": [{"source": "doc", "page": 1}],
                    },
                },
            )

        reply = await self.call(handler, "retrieve", query="电池")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[-1], ("/v1/retrieve", {"query": "电池", "include_content": False}))
        self.assertEqual(reply["data"]["retrieval_debug"][0]["page"], 1)
        self.assertEqual(reply["request_id"], "r1")

    async def test_feedback_times_out_without_resubmitting_or_leaking_the_exception(self):
        calls = []

        def handler(request):
            calls.append(request.url.path)
            raise httpx.ReadTimeout("private connection detail")

        reply = await self.call(handler, "submit_feedback", request_id="req-7", rating="down")
        self.assertEqual(calls, ["/v1/feedback"])
        self.assertEqual(reply["error_code"], "TOOL_TIMEOUT")
        self.assertTrue(reply["handoff"])
        self.assertNotIn("private", str(reply))

    async def test_status_maps_authorization_failure_without_retry(self):
        calls = []

        def handler(request):
            calls.append(request.url.path)
            return httpx.Response(401, json={"detail": "secret"})

        reply = await self.call(handler, "service_status")
        self.assertEqual(calls, ["/health/ready"])
        self.assertEqual(reply["error_code"], "TOOL_DENIED")
        self.assertNotIn("secret", str(reply))
