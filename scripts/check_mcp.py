"""Exercise the actual stdio MCP bridge against an isolated loopback demo server."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from evaluation.retrieval_benchmark import retrieve_from_api
from evaluation.run_answer_ab import retrieve as retrieve_context


async def exercise(api_url: str, key: str, policy: Path) -> None:
    server = StdioServerParameters(
        command=sys.executable,
        args=["-X", "utf8", "-m", "integrations.mcp_server"],
        env={
            "CHBOT_API_BASE_URL": api_url,
            "CHBOT_API_KEY": key,
            "PYTHON_DOTENV_DISABLED": "1",
            "PYTHONUTF8": "1",
        },
    )
    async with stdio_client(server) as (reader, writer), ClientSession(reader, writer) as client:
        await client.initialize()
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert names == {
            "retrieve",
            "service_status",
            "submit_feedback",
            "list_skills",
            "invoke_skill",
        }, names

        async def call(tool, **args):
            result = await client.call_tool(tool, arguments=args)
            assert not result.isError, tool
            return json.loads(result.content[0].text)

        assert (await call("service_status"))["status"] == "ready"
        catalog = await call("list_skills")
        assert "calculator" in {s["name"] for s in catalog["skills"]}
        assert "web-search" not in {s["name"] for s in catalog["skills"]}
        result = await call("invoke_skill", skill="calculator", query="5 * 8")
        assert result["data"]["skill"] == "calculator" and "40" in result["data"]["response"]
        result = await call("invoke_skill", skill="current-time")
        assert result["data"]["skill"] == "current-time"
        query = "ITEM-X1"
        docs = await call("retrieve", query=query)
        assert docs["data"]["retrieval_debug"][0]["page"] == 1
        unknown = await call("retrieve", query="ITEM-X99")
        assert not unknown["data"]["retrieval_debug"]
        reply = await call("invoke_skill", skill="knowledge-qa", query=query)
        assert reply["data"]["citations"][0]["page"] == 1
        vote = await call("submit_feedback", request_id=reply["request_id"], rating="up")
        assert vote["status"] == "success" and vote["data"]["request_id"] == reply["request_id"]
        policy.write_text("blocked_skills: [knowledge-qa]\n", encoding="utf-8")
        rejected = await call("invoke_skill", skill="knowledge-qa", query=query)
        assert rejected["data"]["error_code"] == "SKILL_BLOCKED"
        assert (await call("retrieve", query=query))["error_code"] == "SKILL_BLOCKED"
        assert (await call("retrieve", query="冒烟"))["error_code"] == "SAFETY"
        print("OK: five MCP tools, API authentication, citations, feedback and live denial policy")


async def main():
    with tempfile.TemporaryDirectory(prefix="chbot-mcp-") as folder:
        root = Path(folder)
        corpus = root / "docs"
        corpus.mkdir()
        (corpus / "fixture.json").write_text(
            json.dumps(
                [dict(instruction="ITEM-X1", output="This is a temporary test record.", page=1)]
            ),
            encoding="utf-8",
        )
        policy = root / "policy.yaml"
        policy.write_text("blocked_skills: [web-search]\n", encoding="utf-8")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        key = secrets.token_hex(24)
        env = dict(
            {k: v for k, v in os.environ.items() if not k.upper().startswith("CHBOT_")},
            PYTHON_DOTENV_DISABLED="1",
            CHBOT_MODE="demo",
            CHBOT_LOCAL_KNOWLEDGE=str(corpus),
            CHBOT_REDIS_ENABLED="false",
            CHBOT_VISION_ENABLED="false",
            CHBOT_EAGER_LOAD="true",
            CHBOT_API_KEY=key,
            CHBOT_ENABLE_DEBUG="true",
            CHBOT_SKILL_POLICY=str(policy),
            CHBOT_SKILLS_DIR=str(root / "extensions"),
            CHBOT_ENABLE_WEB_TOOLS="false",
            CHBOT_FEEDBACK_ENABLED="true",
            CHBOT_FEEDBACK_DB_PATH=str(root / "feedback.db"),
            CHBOT_MEMORY_DB_PATH=str(root / "memory.db"),
        )
        with subprocess.Popen(
            [
                sys.executable,
                "-X",
                "utf8",
                "-m",
                "uvicorn",
                "app.service_api:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "error",
                "--no-access-log",
            ],
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as process:
            try:
                async with httpx.AsyncClient(base_url=url, trust_env=False, timeout=2) as api:
                    for _ in range(120):
                        if process.poll() is not None:
                            raise RuntimeError("Demo API exited during startup")
                        try:
                            if (await api.get("/health/ready")).status_code == 200:
                                break
                        except httpx.TransportError:
                            pass
                        await asyncio.sleep(0.2)
                    else:
                        raise TimeoutError("Demo API did not become ready")
                    assert (await api.get("/v1/skills")).status_code == 401
                with patch.dict(os.environ, {"CHBOT_API_KEY": key}):
                    hits = await asyncio.to_thread(
                        retrieve_from_api, url + "/v1/retrieve", "ITEM-X1"
                    )
                    assert hits[0]["page"] == 1 and "content" not in hits[0]
                    hits = await asyncio.to_thread(
                        retrieve_context, url + "/v1/retrieve", "ITEM-X1"
                    )
                    assert "ITEM-X1" in hits[0]["content"]
                await asyncio.wait_for(exercise(url, key, policy), timeout=60)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()


if __name__ == "__main__":
    asyncio.run(main())
