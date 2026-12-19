"""Same-origin browser API. Backend keys are never sent to the SPA."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    Depends,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.conversations import Conversations
from app.demo import Handbook
from app.settings import env_bool, env_int, image_max_mib, vision_enabled
from app.skills import SkillError
from app.workspace import Selection, installed
from memory.long_term import LongTermMemory

DIST = Path(__file__).resolve().parents[1] / "web" / "dist"
COOKIE = "chbot_browser"
SESSION_SECONDS = 30 * 86400


@dataclass(frozen=True)
class Browser:
    history: Conversations
    owner: str

    def session(self, thread_id: str) -> str:
        return f"web/{self.owner}/{thread_id}"


class Login(BaseModel):
    password: str = Field(default="", max_length=1024)


class KnowledgeQuery(BaseModel):
    q: str = Field(default="", max_length=500)


class Rename(BaseModel):
    title: str = Field(min_length=1, max_length=80)


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    language: Literal["", "中文", "英文"] = ""
    style: Literal["", "简洁", "详细", "分点"] = ""


class Vote(BaseModel):
    request_id: str = Field(pattern=r"^web_[0-9a-f]{32}$")
    rating: Literal["up", "down"]
    comment: str = Field(default="", max_length=1000)


def _check_request(request: Request) -> None:
    origin = request.headers.get("origin")
    expected_origin = f"{request.url.scheme}://{request.headers.get('host', '')}"
    if (
        request.headers.get("X-Chbot-Client") != "web"
        or (origin is not None and origin != expected_origin)
        or request.headers.get("sec-fetch-site") == "cross-site"
    ):
        raise HTTPException(403, "仅接受来自本站的请求")
    if os.getenv("CHBOT_API_KEY", "").strip() and not os.getenv("CHBOT_WEB_PASSWORD", "").strip():
        raise HTTPException(403, "服务已启用 API 密钥。请为网页单独配置 CHBOT_WEB_PASSWORD。")


def _owner(token: str) -> str:
    # Rotating the deployment password invalidates cookies created with the previous password.
    password = os.getenv("CHBOT_WEB_PASSWORD", "")
    return "browser:" + hashlib.sha256(f"{password}\0{token}".encode()).hexdigest()


def _require(value):
    if not value:
        raise HTTPException(404, "未找到这条记录")
    return value


def _article(doc, *, example: bool) -> dict:
    meta = doc.metadata
    body = doc.page_content
    body = body[:800]
    return {
        "title": meta.get("chapter") or meta.get("source") or "检索结果",
        "source": meta.get("source", ""),
        "category": meta.get("category", "知识库"),
        "page": meta.get("page"),
        "url": meta.get("url"),
        "content": body,
        "query": doc.page_content.splitlines()[0].removeprefix("问题：") if example else None,
    }


def install_web(app, get_runtime, get_store, stream):
    """Mount the built client at / and keep the public /v1 protocol independent."""
    router = APIRouter(prefix="/api", tags=["web"], dependencies=[Depends(_check_request)])

    def identity(request: Request) -> Browser:
        token = request.cookies.get(COOKIE)
        history = Conversations(get_store())
        if token and history.session_valid(owner := _owner(token)):
            return Browser(history, owner)
        raise HTTPException(401, "请重新连接工作区")

    current_browser = Depends(identity)

    @router.post("/bootstrap")
    def bootstrap(request: Request, response: Response, body: Login):
        history = Conversations(get_store())
        token = request.cookies.get(COOKIE)
        password = os.getenv("CHBOT_WEB_PASSWORD", "")
        if not token or not history.session_valid(_owner(token)):
            if password and not hmac.compare_digest(body.password.encode(), password.encode()):
                raise HTTPException(401, "请输入正确的网页访问口令")
            token = secrets.token_urlsafe(32)
            history.create_session(_owner(token), SESSION_SECONDS)
            response.set_cookie(
                COOKIE,
                token,
                path="/api",
                httponly=True,
                samesite="strict",
                secure=request.url.scheme == "https",
                max_age=SESSION_SECONDS,
            )
        runtime = get_runtime()
        demo = runtime.demo
        try:
            can_upload = vision_enabled() and bool(runtime.skills.check("image-diagnosis"))
        except SkillError:
            can_upload = False
        return {
            "mode": "demo" if demo else "production",
            "answerSource": runtime.workspaces.settings(_owner(token))["provider"] if demo else "",
            "threads": history.list_threads(_owner(token)),
            "vision": can_upload,
            "image_max_mib": image_max_mib(),
            "feedback": env_bool("CHBOT_FEEDBACK_ENABLED", True),
            "suggestions": [],
        }

    def workspace():
        runtime = get_runtime()
        if not runtime.demo:
            raise HTTPException(403, "生产模式由部署者管理模型和知识库。")
        return runtime.workspaces

    @router.get("/model")
    def model(browser: Browser = current_browser):
        return workspace().settings(browser.owner)

    @router.get("/model/ollama")
    def local_models(browser: Browser = current_browser):
        workspace()
        return {"models": installed()}

    @router.post("/model/test")
    def test_connection(options: Selection, browser: Browser = current_browser):
        return workspace().configure(browser.owner, options, False)

    @router.put("/model")
    def apply_model(options: Selection, browser: Browser = current_browser):
        return workspace().configure(browser.owner, options, True)

    @router.get("/documents")
    def documents(browser: Browser = current_browser):
        manager = workspace()
        with get_store().connection() as db:
            return {"files": list(manager.documents(db, browser.owner))}

    @router.post("/documents")
    def upload_document(file: UploadFile, browser: Browser = current_browser):
        return workspace().update(
            get_store(), browser.owner, file.filename or "", file.file.read(131073)
        )

    @router.delete("/documents")
    def delete_document(name: str, browser: Browser = current_browser):
        return workspace().update(get_store(), browser.owner, name)

    @router.get("/threads/{thread_id}")
    def get_thread(thread_id: str, browser: Browser = current_browser):
        return _require(browser.history.get_thread(browser.owner, thread_id))

    @router.patch("/threads/{thread_id}")
    def rename_thread(thread_id: str, data: Rename, browser: Browser = current_browser):
        title = data.title.strip()
        if not title:
            raise HTTPException(422, "标题不能为空")
        _require(browser.history.rename(browser.owner, thread_id, title))
        return {"title": title}

    @router.delete("/threads/{thread_id}")
    async def remove_thread(thread_id: str, browser: Browser = current_browser):
        _require(await run_in_threadpool(browser.history.delete, browser.owner, thread_id))
        cleared = await get_runtime().forget_session(browser.session(thread_id))
        return {"deleted": True, "short_term_cleared": cleared}

    @router.post("/chat")
    async def chat(
        request: Request,
        query: Annotated[str, Form(max_length=8000)],
        thread_id: Annotated[str | None, Form(pattern=r"^[0-9a-f]{32}$")] = None,
        image: UploadFile | None = None,
        browser: Browser = current_browser,
    ):
        query = query.strip()
        if not query:
            raise HTTPException(422, "问题不能为空")
        if thread_id:
            _require(await run_in_threadpool(browser.history.owns, browser.owner, thread_id))
        return await stream(
            request, query, thread_id or uuid.uuid4().hex, browser, not thread_id, image
        )

    @router.post("/feedback")
    def vote(data: Vote, browser: Browser = current_browser):
        if not env_bool("CHBOT_FEEDBACK_ENABLED", True):
            raise HTTPException(403, "反馈功能未启用")
        _require(browser.history.owns_turn(browser.owner, data.request_id))
        try:
            return get_store().submit_feedback(
                request_id=data.request_id,
                rating=data.rating,
                categories=[],
                comment=data.comment.strip(),
                expected_answer="",
            )
        except KeyError as exc:
            raise HTTPException(404, "未找到该回答") from exc

    @router.get("/memory")
    def memories(browser: Browser = current_browser):
        try:
            return LongTermMemory().inspect(browser.owner)
        except (OSError, sqlite3.Error) as exc:
            raise HTTPException(503, "长期记忆暂时不可用") from exc

    @router.put("/memory/preferences")
    def preferences(data: Preferences, browser: Browser = current_browser):
        db = LongTermMemory()
        try:
            db.set_preferences(browser.owner, data.language, data.style)
            return db.inspect(browser.owner)
        except (OSError, sqlite3.Error) as exc:
            raise HTTPException(503, "偏好未保存，请稍后重试") from exc

    @router.delete("/memory/{slot}")
    def forget(slot: str, browser: Browser = current_browser):
        db = LongTermMemory()
        try:
            _require(db.forget_summary(browser.owner, slot))
            return db.inspect(browser.owner)
        except (OSError, sqlite3.Error) as exc:
            raise HTTPException(503, "暂时无法更新长期记忆") from exc

    @router.get("/skills")
    def skills(browser: Browser = current_browser):
        try:
            return {"skills": get_runtime().skills.list(public=True)}
        except SkillError as exc:
            raise HTTPException(503, "技能策略暂时不可用") from exc

    @router.post("/knowledge")
    async def search_body(body: KnowledgeQuery, browser: Browser = current_browser):
        return await search(body.q, browser)

    @router.get("/knowledge", deprecated=True)
    async def search(
        q: str = Query(default="", max_length=500), browser: Browser = current_browser
    ):
        runtime = get_runtime()
        query = q.strip()
        try:
            await run_in_threadpool(runtime.skills.guard_retrieval, query)
        except SkillError as exc:
            raise HTTPException(403, "当前策略不允许此检索") from exc
        if runtime.demo:
            catalog = (
                await run_in_threadpool(
                    runtime.workspaces.lookup,
                    get_store(),
                    browser.owner,
                    runtime.retriever,
                )
                or Handbook()
            )
            docs = await run_in_threadpool(catalog.search, query)
        elif query:
            try:
                _, docs = await runtime.retrieve(query)
            except (RuntimeError, OSError, ValueError) as exc:
                raise HTTPException(503, "知识库暂时不可用") from exc
        else:
            docs = []
        return {"items": [_article(doc, example=runtime.demo) for doc in docs]}

    @router.get("/status")
    def status(browser: Browser = current_browser):
        runtime = get_runtime()
        selected = runtime.workspaces.client(browser.owner) if runtime.demo else None
        return {
            "backend": getattr(runtime.retriever, "active_backend", None),
            "memory": runtime.memory_status(),
            "provider": selected.model
            if selected
            else ("本地检索" if runtime.demo else os.getenv("CHBOT_PROVIDER", "ollama")),
            "ttl": env_int("CHBOT_REDIS_TTL_SECONDS", 86400),
            "turns": env_int("CHBOT_HISTORY_TURNS", 10),
        }

    app.include_router(router)
    if (DIST / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

        @app.get("/", include_in_schema=False)
        def home():
            return FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache"})
