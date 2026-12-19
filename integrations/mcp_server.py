"""Run with python -m integrations.mcp_server. Only the API process loads models."""

from __future__ import annotations

import os
from typing import Any, Literal

import httpx
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP


def create_server(client: httpx.AsyncClient) -> FastMCP:
    server = FastMCP("chbot", log_level="WARNING")

    async def call(path: str, payload: dict | None = None, *, attempts: int = 2) -> dict:
        for _ in range(attempts):
            try:
                response = await client.request(
                    "GET" if payload is None else "POST", path, json=payload
                )
                response.raise_for_status()
                result = response.json()
                if not isinstance(result, dict):
                    return {
                        "status": "error",
                        "error_code": "INVALID_TOOL_RESPONSE",
                        "handoff": True,
                    }
                return result
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status in (401, 403):
                    code = "TOOL_DENIED"
                    try:
                        body = exc.response.json()
                        detail = body.get("detail") if isinstance(body, dict) else None
                        if isinstance(detail, str) and detail in {
                            "SKILL_BLOCKED",
                            "REQUEST_BLOCKED",
                            "SAFETY",
                            "POLICY_UNAVAILABLE",
                            "SKILL_UNAVAILABLE",
                        }:
                            code = detail
                    except ValueError:
                        pass
                    break
                if status < 500 and status not in (408, 429):
                    code = "INVALID_REQUEST"
                    break
                code = "TOOL_UNAVAILABLE"
            except httpx.TimeoutException:
                code = "TOOL_TIMEOUT"
            except httpx.RequestError:
                code = "TOOL_UNAVAILABLE"
            except ValueError:
                code = "INVALID_TOOL_RESPONSE"
                break
        return {"status": "error", "error_code": code, "handoff": True}

    @server.tool(structured_output=False)
    async def list_skills() -> dict[str, Any]:
        """List available chbot skills. Returns descriptions, never files or administrator actions."""
        result = await call("/v1/skills")
        if "skills" in result:
            result["skills"] = [s for s in result["skills"] if s.get("handler") != "image"]
        return result

    @server.tool(structured_output=False)
    async def invoke_skill(
        skill: str, query: str = "", session_id: str | None = None
    ) -> dict[str, Any]:
        """Run an installed text skill. The clock and static guides need no query. Keep each session private to one user."""
        payload = {"skill": skill, "query": query}
        if session_id:
            payload["session_id"] = session_id
        return await call("/v1/chat", payload, attempts=1)

    @server.tool(structured_output=False)
    async def retrieve(query: str) -> dict[str, Any]:
        """Retrieve ranked local knowledge and source references; never search the web."""
        return await call("/v1/retrieve", {"query": query, "include_content": False})

    @server.tool(structured_output=False)
    async def submit_feedback(
        request_id: str, rating: Literal["up", "down"], comment: str = ""
    ) -> dict[str, Any]:
        """Submit explicit user feedback for a known request ID, without automatic retries."""
        return await call(
            "/v1/feedback",
            {"request_id": request_id, "rating": rating, "comment": comment},
            attempts=1,
        )

    @server.tool(structured_output=False)
    async def service_status() -> dict[str, Any]:
        """Check readiness of the local service, retriever and model provider."""
        return await call("/health/ready")

    return server


if __name__ == "__main__":
    load_dotenv()
    api_key = os.getenv("CHBOT_API_KEY", "").strip()
    api = httpx.AsyncClient(
        base_url=os.getenv("CHBOT_API_BASE_URL", "http://127.0.0.1:8000"),
        headers={"X-API-Key": api_key} if api_key else {},
        timeout=httpx.Timeout(float(os.getenv("CHBOT_TOOL_TIMEOUT", "30")), connect=3),
        trust_env=False,
    )
    create_server(api).run(transport="stdio")
