"""Production FastAPI entry point for the LangGraph support agent."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
import time
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal
from weakref import WeakValueDictionary

import anyio
from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool

from app.agent import Chatbot
from app.answers import retrieval_debug_payload as _retrieval_debug_payload
from app.demo import Handbook, HandbookAnswers
from app.feedback_store import (
    ALLOWED_FEEDBACK_CATEGORIES,
    DuplicateInteraction,
    feedback_store,
)
from app.providers import build_chat_model, provider_status
from app.settings import env_bool as _env_bool
from app.settings import env_int as _env_int
from app.settings import image_max_mib, vision_enabled
from app.skills import SkillError, SkillRegistry, valid_name
from app.web import DIST, Browser, install_web
from app.workspace import Workspaces
from memory.long_term import LongTermMemory
from memory.redis_history import RedisChatHistory, create_redis_client
from rag.knowledge_retriever import get_knowledge_retriever

LOGGER = logging.getLogger("chbot.service")
SERVICE_NAME = "chbot"
ASSISTANT_NAME = "chbot"
SERVICE_VERSION = "4.0.0"


def _cors_origins() -> list[str]:
    value = os.getenv("CHBOT_CORS_ORIGINS", "").strip()
    return [item.strip() for item in value.split(",") if item.strip()]


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(default="", max_length=8000)
    session_id: str = Field(
        default_factory=lambda: uuid.uuid4().hex,
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9_.:@-]+$",
    )
    skill: str | None = Field(default=None, min_length=1, max_length=64)
    evaluate: bool = False
    ground_truth: str | None = Field(default=None, max_length=12000)
    debug: bool = False

    @model_validator(mode="after")
    def validate_query(self):
        self.query = self.query.strip()
        if self.skill and not valid_name(self.skill):
            raise ValueError("Invalid skill name")
        if not self.query:
            if not self.skill:
                raise ValueError("query must not be blank")
            self.query = "/" + self.skill
        return self


class RetrieveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=8000)
    include_content: bool = False

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("query must not be blank")
        return value


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9_.:@-]+$",
    )
    rating: Literal["up", "down"]
    categories: list[str] = Field(default_factory=list, max_length=8)
    comment: str = Field(default="", max_length=4000)
    expected_answer: str = Field(default="", max_length=12000)

    @field_validator("categories")
    @classmethod
    def validate_categories(cls, value: list[str]) -> list[str]:
        categories = list(dict.fromkeys(item.strip() for item in value if item.strip()))
        invalid = sorted(set(categories) - ALLOWED_FEEDBACK_CATEGORIES)
        if invalid:
            raise ValueError("unsupported categories: " + ", ".join(invalid))
        return categories

    @field_validator("comment", "expected_answer")
    @classmethod
    def trim_optional_text(cls, value: str) -> str:
        return value.strip()


class ChatData(BaseModel):
    response: str
    skill: str | None = None
    skill_title: str | None = None
    citations: list[dict[str, Any]] = Field(default_factory=list)
    handoff: bool = False
    error_code: str | None = None
    memory_warning: bool = False
    sources: list[str] = Field(default_factory=list)
    retrieval_backend: str | None = None
    ragas: dict[str, Any] | None = None
    retrieval_debug: list[dict[str, Any]] | None = None


class ChatResponse(BaseModel):
    status: Literal["success"] = "success"
    request_id: str
    session_id: str
    data: ChatData


class RetrieveData(BaseModel):
    retrieval_backend: str
    retrieval_debug: list[dict[str, Any]]


class RetrieveResponse(BaseModel):
    status: Literal["success"] = "success"
    request_id: str
    data: RetrieveData


class ServiceRuntime:
    """Share expensive clients, serializing turns per identity even during LRU eviction."""

    def __init__(self) -> None:
        self.demo = os.getenv("CHBOT_MODE", "production").lower() == "demo"
        self.workspaces = Workspaces()
        self.skills = SkillRegistry()
        self.skill_calls: dict[str, int] = {}
        self.active_request_ids: set[str] = set()
        self.refusals: dict[str, int] = {}
        self.max_concurrency = _env_int("CHBOT_MAX_CONCURRENCY", 1)
        self.max_sessions = _env_int("CHBOT_MAX_SESSIONS", 64)
        self._semaphore = asyncio.Semaphore(self.max_concurrency)
        self._init_lock = asyncio.Lock()
        self._session_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._sessions: OrderedDict[str, Chatbot] = OrderedDict()
        self.retriever = None
        self.model = None
        self.redis = None
        self.initialized = False
        self.load_error: str | None = None
        self.started_at = time.time()
        self.requests_total = 0
        self.requests_failed = 0
        self.handoffs = 0
        self.memory_warnings = 0
        self.total_request_seconds = 0.0

    async def _initialize(self) -> None:
        async with self._init_lock:
            if self.initialized:
                return
            try:
                if self.demo:
                    self.retriever = Handbook()
                    self.model = HandbookAnswers()
                else:
                    self.retriever = await run_in_threadpool(get_knowledge_retriever)
                    self.model = await run_in_threadpool(build_chat_model)
                self.redis = create_redis_client()
                self.memory = LongTermMemory()
            except Exception as exc:
                self.load_error = type(exc).__name__
                raise
            self.initialized = True
            self.load_error = None

    async def start(self) -> None:
        if _env_bool("CHBOT_EAGER_LOAD", True):
            try:
                await self._initialize()
            except Exception:  # noqa: BLE001 - expose /health even when provider startup failed
                LOGGER.warning("Runtime unavailable at startup: %s", self.load_error)

    async def close(self) -> None:
        if self.redis is not None:
            await run_in_threadpool(self.redis.close)
        self._sessions.clear()
        self.initialized = False

    async def forget_session(self, session: str) -> bool:
        lock = self._session_locks.setdefault(session, asyncio.Lock())
        async with lock:
            bot = self._sessions.pop(session, None)
            history = bot.redis_memory if bot else RedisChatHistory(session, client=self.redis)
            return await run_in_threadpool(history.clear_session)

    async def chat(
        self,
        request: ChatRequest,
        *,
        session: str,
        owner: str,
        request_id: str,
        on_delta=None,
        image=None,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        self.requests_total += 1
        # Locks outlive eviction while another caller holds or awaits them.
        lock = self._session_locks.setdefault(session, asyncio.Lock())
        try:
            async with lock, self._semaphore:
                await self._initialize()
                retriever, model = self.retriever, self.model
                if self.demo and owner.startswith("browser:"):
                    retriever = await run_in_threadpool(
                        self.workspaces.lookup, feedback_store, owner, retriever
                    )
                    model = self.workspaces.client(owner) or model
                bot = self._sessions.pop(session, None)
                if (
                    bot is None
                    or bot.knowledge_retriever is not retriever
                    or bot.chatmodel is not model
                ):
                    # A later /retrieve can recover an unavailable index. Preserve the
                    # local fallback window even if Redis is still offline.
                    history = (
                        bot.redis_memory if bot else RedisChatHistory(session, client=self.redis)
                    )
                    bot = Chatbot(
                        session_id=session,
                        owner=owner,
                        history=history,
                        retriever=retriever,
                        model=model,
                        long_term=self.memory,
                        skills=self.skills,
                    )
                try:
                    result = await run_in_threadpool(
                        bot.run,
                        request.query,
                        request.evaluate,
                        request.ground_truth,
                        request_id=request_id,
                        skill=request.skill,
                        on_delta=on_delta,
                        image=image,
                    )
                finally:
                    # Retain only history for private workspaces, never a replaced key or index.
                    if self.demo and owner.startswith("browser:"):
                        bot = Chatbot(
                            session_id=session,
                            owner=owner,
                            history=bot.redis_memory,
                            retriever=self.retriever,
                            model=self.model,
                            long_term=self.memory,
                            skills=self.skills,
                        )
                    self._sessions[session] = bot
                    while len(self._sessions) > self.max_sessions:
                        self._sessions.popitem(last=False)
            if selected := result.get("skill"):
                self.skill_calls[selected] = self.skill_calls.get(selected, 0) + 1
            if error := result.get("error_code"):
                self.refusals[error] = self.refusals.get(error, 0) + 1
            self.handoffs += int(result["handoff"])
            self.memory_warnings += int(result["memory_warning"])
            return result
        except Exception:
            self.requests_failed += 1
            raise
        finally:
            self.total_request_seconds += time.perf_counter() - started

    async def retrieve(self, query: str) -> tuple[Any, list[Any]]:
        started = time.perf_counter()
        self.requests_total += 1
        try:
            async with self._semaphore:
                async with self._init_lock:
                    if self.retriever is None:
                        self.retriever = (
                            Handbook()
                            if self.demo
                            else await run_in_threadpool(get_knowledge_retriever)
                        )
                if self.retriever is None:
                    raise RuntimeError("Knowledge retriever is unavailable")
                documents = await run_in_threadpool(self.retriever.invoke, query)
            return self.retriever, documents
        except Exception:
            self.requests_failed += 1
            raise
        finally:
            self.total_request_seconds += time.perf_counter() - started

    def memory_status(self) -> dict[str, str]:
        if not self.initialized:
            return {"short_term": "uninitialized", "long_term": "uninitialized"}
        try:
            connected = self.redis is not None and self.redis.ping()
        except RedisError:
            connected = False
        return {
            "short_term": "redis" if connected else "local",
            "long_term": "sqlite" if self.memory.available() else "unavailable",
        }

    def metrics(self) -> dict[str, Any]:
        return {
            "uptime_seconds": round(time.time() - self.started_at, 3),
            "initialized": self.initialized,
            "active_sessions": len(self._sessions)
            + sum(lock.locked() for lock in self._session_locks.values()),
            "max_sessions": self.max_sessions,
            "max_concurrency": self.max_concurrency,
            "requests_total": self.requests_total,
            "requests_failed": self.requests_failed,
            "handoffs": self.handoffs,
            "skill_calls": dict(self.skill_calls),
            "error_codes": dict(self.refusals),
            "memory_warnings": self.memory_warnings,
            "average_request_seconds": round(
                self.total_request_seconds / max(1, self.requests_total), 4
            ),
        }


runtime = ServiceRuntime()


@asynccontextmanager
async def lifespan(_: FastAPI):
    await runtime.start()
    try:
        yield
    finally:
        await runtime.close()


app = FastAPI(
    title="chbot API",
    description="LangGraph + Redis + SQLite + Milvus hybrid RAG service for chbot.",
    version=SERVICE_VERSION,
    lifespan=lifespan,
)

origins = _cors_origins()
if origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-API-Key", "X-Request-ID", "X-User-ID"],
    )


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    # FastAPI's default validation response includes the rejected input.
    return JSONResponse(
        status_code=422,
        content={"detail": "Invalid request", "request_id": request.state.request_id},
    )


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID", "").strip() or uuid.uuid4().hex
    request.state.request_id = (
        request_id if re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", request_id) else uuid.uuid4().hex
    )
    if request.url.path == "/api/chat":
        request.state.request_id = "web_" + uuid.uuid4().hex
    elif request.state.request_id.startswith("web_"):
        request.state.request_id = uuid.uuid4().hex
    response = await call_next(request)
    if not request.url.path.startswith("/assets/"):
        response.headers["Cache-Control"] = "no-store"
    if request.url.path == "/":
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            "object-src 'none'; frame-ancestors 'none'; base-uri 'self'"
        )
        response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Request-ID"] = request.state.request_id
    return response


async def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    expected = os.getenv("CHBOT_API_KEY", "").strip()
    if not expected:
        if os.getenv("CHBOT_WEB_PASSWORD", ""):
            raise HTTPException(403, "Set CHBOT_API_KEY to enable service clients")
        return
    supplied = x_api_key or ""
    if not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
        )


async def unique_request_id(request: Request):
    """Keep a supplied correlation ID exclusive until the entire stream completes."""
    if not request.headers.get("X-Request-ID"):
        yield
        return
    rid = _request_id(request)
    active = runtime.active_request_ids
    if rid in active:
        raise HTTPException(409, "Request ID already in use")
    active.add(rid)
    try:
        if _env_bool("CHBOT_FEEDBACK_ENABLED", True):
            try:
                if await run_in_threadpool(feedback_store.has_interaction, rid):
                    raise HTTPException(409, "Request ID already recorded")
            except (OSError, sqlite3.Error):
                LOGGER.warning("Request ID lookup unavailable")
        yield
    finally:
        active.discard(rid)


def require_skill_admin(x_skill_admin_key: str | None = Header(default=None)) -> None:
    expected = os.getenv("CHBOT_SKILL_ADMIN_KEY", "").strip()
    if not expected:
        raise HTTPException(403, "Skill management is disabled")
    if not hmac.compare_digest((x_skill_admin_key or "").encode(), expected.encode()):
        raise HTTPException(401, "Invalid skill administrator key")


@app.get("/v1/skills", tags=["skills"], dependencies=[Depends(require_api_key)])
def available_skills():
    try:
        return {"skills": runtime.skills.list(public=True)}
    except SkillError as exc:
        raise HTTPException(503, exc.code) from exc


@app.post("/v1/skills/reload", tags=["skills"], dependencies=[Depends(require_skill_admin)])
def reload_skills():
    runtime.skills.refresh(force=True)
    try:
        return {"skills": runtime.skills.list(), "errors": runtime.skills.errors}
    except SkillError as exc:
        raise HTTPException(503, exc.code) from exc


@app.put("/v1/skills/{name}", tags=["skills"], dependencies=[Depends(require_skill_admin)])
@app.delete("/v1/skills/{name}", tags=["skills"], dependencies=[Depends(require_skill_admin)])
def set_registration(request: Request, name: str):
    enable = request.method == "PUT"
    try:
        if enable:
            runtime.skills.register(name)
        else:
            runtime.skills.unregister(name)
    except SkillError as exc:
        raise HTTPException(404 if exc.code == "SKILL_UNAVAILABLE" else 403, exc.code) from exc
    return {"name": name, "enabled": enable}


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", uuid.uuid4().hex)


@app.get("/v1" if (DIST / "index.html").is_file() else "/", tags=["service"])
async def root() -> dict[str, Any]:
    return {
        "service": SERVICE_NAME,
        "assistant": ASSISTANT_NAME,
        "status": "ok",
        "version": SERVICE_VERSION,
        "docs": "/docs",
        "chat": "/v1/chat",
        "stream": "/v1/chat/stream",
        "image": "/v1/chat/image",
        "retrieve": "/v1/retrieve",
        "feedback": "/v1/feedback",
    }


@app.get("/health/live", tags=["health"])
async def health_live() -> dict[str, Any]:
    return {"status": "ok", "service": SERVICE_NAME, "version": SERVICE_VERSION}


@app.get("/health/ready", tags=["health"])
async def health_ready() -> dict[str, Any]:
    retriever = runtime.retriever
    backend = getattr(retriever, "active_backend", None)
    provider = (
        {"provider": "local", "available": True}
        if runtime.demo
        else await run_in_threadpool(provider_status)
    )
    require_milvus = not runtime.demo and _env_bool("CHBOT_REQUIRE_MILVUS", True)
    checks = {
        "runtime_initialized": runtime.initialized,
        "retriever_available": retriever is not None,
        "retrieval_backend": backend,
        "milvus_required": require_milvus,
        "milvus_active": backend == "milvus",
        "provider": provider,
        "memory": await run_in_threadpool(runtime.memory_status),
    }
    if provider["provider"] == "ollama":
        checks["ollama"] = provider
    ready = (
        runtime.initialized
        and retriever is not None
        and (not require_milvus or backend == "milvus")
        and bool(provider.get("available"))
        and runtime.load_error is None
    )
    if not ready:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "status": "not_ready",
                "checks": checks,
                "load_error": runtime.load_error,
            },
        )
    return {"status": "ready", "checks": checks}


@app.get("/metrics", tags=["compatibility"], dependencies=[Depends(require_api_key)])
@app.get("/v1/metrics", tags=["service"], dependencies=[Depends(require_api_key)])
async def service_metrics() -> dict[str, Any]:
    return {"status": "success", "data": runtime.metrics()}


def _validate_chat(request: Request, payload: ChatRequest) -> tuple[str, str]:
    if payload.evaluate and not _env_bool("CHBOT_ENABLE_EVALUATION", False):
        raise HTTPException(status_code=403, detail="Online RAGAS evaluation is disabled")
    if payload.debug and not _env_bool("CHBOT_ENABLE_DEBUG", False):
        raise HTTPException(status_code=403, detail="Retrieval debug output is disabled")
    # Only a trusted, authenticated gateway may assert an identity across sessions.
    user_id = request.headers.get("X-User-ID")
    if user_id is None:
        return payload.session_id, f"session:{payload.session_id}"
    if not os.getenv("CHBOT_API_KEY", "").strip():
        raise HTTPException(
            status_code=403, detail="Cross-session identity requires API authentication"
        )
    if not re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", user_id):
        raise HTTPException(status_code=422, detail="Invalid user identity")
    scope = hashlib.sha256(f"{user_id}\0{payload.session_id}".encode()).hexdigest()
    return f"user/{scope}", f"user:{user_id}"


async def _chat_impl(
    request: Request,
    payload: ChatRequest,
    *,
    on_delta=None,
    image=None,
    browser: Browser | None = None,
    new_thread: bool = False,
) -> ChatResponse:
    if browser:
        session, owner = browser.session(payload.session_id), browser.owner
    else:
        session, owner = _validate_chat(request, payload)
    request_id = _request_id(request)
    started = time.perf_counter()
    try:
        result = await runtime.chat(
            payload,
            session=session,
            owner=owner,
            request_id=request_id,
            on_delta=on_delta,
            image=image,
        )
    except Exception as exc:
        LOGGER.warning("Chat %s failed (%s)", request_id, type(exc).__name__)
        raise HTTPException(status_code=503, detail="Chat temporarily unavailable") from exc

    data = ChatData(
        response=result["output"],
        skill=result.get("skill"),
        skill_title=result.get("skill_title"),
        sources=result["sources"],
        citations=result["citations"],
        handoff=result["handoff"],
        error_code=result["error_code"],
        memory_warning=result["memory_warning"],
        retrieval_backend=result["retrieval_backend"],
        ragas=result.get("ragas"),
        retrieval_debug=_retrieval_debug_payload(result["_documents"]) if payload.debug else None,
    )
    restricted = data.error_code in {"REQUEST_BLOCKED", "POLICY_UNAVAILABLE"}
    if browser:
        await run_in_threadpool(
            browser.history.append,
            owner=owner,
            thread_id=payload.session_id,
            new_thread=new_thread,
            request_id=request_id,
            question="[受限请求已隐藏]" if restricted else payload.query,
            response=data.model_dump(),
            has_image=image is not None,
            duration=time.perf_counter() - started,
        )
    elif not restricted and _env_bool("CHBOT_FEEDBACK_ENABLED", True):
        try:
            await run_in_threadpool(
                feedback_store.record_interaction,
                request_id=request_id,
                session_id=session,
                query=payload.query,
                response=data.response,
                sources=data.sources,
                retrieval_backend=data.retrieval_backend,
                duration_seconds=time.perf_counter() - started,
                evidence=data.model_dump(
                    include={
                        "citations",
                        "skill",
                        "skill_title",
                        "handoff",
                        "error_code",
                        "memory_warning",
                    }
                ),
            )
        except DuplicateInteraction as exc:
            raise HTTPException(409, "Request ID already recorded") from exc
        except (sqlite3.Error, OSError, ValueError):
            LOGGER.warning("Could not record interaction %s", request_id)
    return ChatResponse(request_id=request_id, session_id=payload.session_id, data=data)


def _sse(event: str, request_id: str, **data) -> str:
    payload = json.dumps({"request_id": request_id, **data}, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


async def _stream_events(
    request: Request,
    payload: ChatRequest,
    *,
    browser=None,
    new_thread=False,
    image=None,
):
    request_id = _request_id(request)
    yield _sse("meta", request_id, session_id=payload.session_id)
    heartbeat = max(0.01, float(os.getenv("CHBOT_HEARTBEAT_SECONDS", "10")))
    send, receive = anyio.create_memory_object_stream(32)

    def emit(text: str) -> None:
        # Backpressure: a slow consumer cannot fill an unbounded token queue.
        anyio.from_thread.run(send.send, ("delta", {"delta": text}))

    async def produce():
        async with send:
            try:
                response = await _chat_impl(
                    request,
                    payload,
                    on_delta=emit,
                    browser=browser,
                    new_thread=new_thread,
                    image=image,
                )
                data = response.data
                await send.send(("sources", {"sources": data.sources, "citations": data.citations}))
                info = data.model_dump(
                    exclude={"response", "sources", "citations"}, exclude_none=True
                )
                await send.send(
                    (
                        "done",
                        {
                            "status": response.status,
                            "session_id": response.session_id,
                            **info,
                        },
                    )
                )
            except (anyio.BrokenResourceError, anyio.ClosedResourceError):
                return
            except Exception:  # noqa: BLE001 - no upstream exception text may enter an open SSE stream
                await send.send(("error", {"error_code": "CHAT_FAILED", "handoff": True}))

    async with anyio.create_task_group() as group, receive:
        group.start_soon(produce)
        while True:
            try:
                with anyio.move_on_after(heartbeat) as scope:
                    event, data = await receive.receive()
            except anyio.EndOfStream:
                break
            if scope.cancel_called:
                yield _sse("heartbeat", request_id)
            else:
                yield _sse(event, request_id, **data)


class EventStreamResponse(StreamingResponse):
    media_type = "text/event-stream"


@app.post(
    "/stream",
    tags=["compatibility"],
    dependencies=[Depends(require_api_key), Depends(unique_request_id)],
    response_class=EventStreamResponse,
)
@app.post(
    "/v1/stream",
    tags=["chat"],
    dependencies=[Depends(require_api_key), Depends(unique_request_id)],
    response_class=EventStreamResponse,
)
@app.post(
    "/v1/chat/stream",
    tags=["chat"],
    dependencies=[Depends(require_api_key), Depends(unique_request_id)],
    response_class=EventStreamResponse,
)
async def stream_chat(request: Request, payload: ChatRequest) -> StreamingResponse:
    _validate_chat(request, payload)
    return EventStreamResponse(
        _stream_events(request, payload),
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post(
    "/v1/chat/image",
    tags=["chat"],
    dependencies=[Depends(require_api_key), Depends(unique_request_id)],
    response_model_exclude_none=True,
)
async def chat_image(
    request: Request,
    image: Annotated[UploadFile, File()],
    question: str = Form(default="请提取图中的可见信息。", min_length=1, max_length=4000),
    session_id: str | None = Form(default=None, pattern=r"^[A-Za-z0-9_.:@-]{1,128}$"),
) -> ChatResponse:
    if not question.strip():
        raise HTTPException(422, "Question must not be blank")
    content = await _read_image(image)
    payload = ChatRequest(query=question, session_id=session_id or uuid.uuid4().hex)
    return await _chat_impl(request, payload, image=(content, image.content_type))


async def _read_image(image: UploadFile) -> bytes:
    if not vision_enabled():
        raise HTTPException(409, "未启用图片诊断")
    if image.content_type not in {
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/bmp",
        "image/tiff",
    }:
        raise HTTPException(415, "Unsupported image type")
    limit = image_max_mib() * 1024 * 1024
    content = await image.read(limit + 1)
    if not content or len(content) > limit:
        raise HTTPException(413, "Invalid image size")
    return content


async def _web_stream(request, query, thread_id, browser, new_thread, upload):
    image = (await _read_image(upload), upload.content_type) if upload else None
    payload = ChatRequest(query=query, session_id=thread_id)
    return EventStreamResponse(
        _stream_events(request, payload, browser=browser, new_thread=new_thread, image=image),
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


install_web(app, lambda: runtime, lambda: feedback_store, _web_stream)


@app.post(
    "/v1/chat",
    response_model=ChatResponse,
    response_model_exclude_none=True,
    tags=["chat"],
    dependencies=[Depends(require_api_key), Depends(unique_request_id)],
)
async def chat_v1(request: Request, payload: ChatRequest) -> ChatResponse:
    return await _chat_impl(request, payload)


@app.post(
    "/chat",
    response_model=ChatResponse,
    response_model_exclude_none=True,
    tags=["compatibility"],
    dependencies=[Depends(require_api_key), Depends(unique_request_id)],
)
async def chat_compatibility(request: Request, payload: ChatRequest) -> ChatResponse:
    """Backward-compatible alias used by Postman and the Feishu integration."""
    return await _chat_impl(request, payload)


async def _retrieve_impl(request: Request, payload: RetrieveRequest) -> RetrieveResponse:
    if payload.include_content and not _env_bool("CHBOT_ENABLE_DEBUG", False):
        raise HTTPException(status_code=403, detail="Retrieval content output is disabled")
    try:
        await run_in_threadpool(runtime.skills.guard_retrieval, payload.query)
        retriever, documents = await runtime.retrieve(payload.query)
    except SkillError as exc:
        raise HTTPException(403, exc.code) from exc
    except Exception as exc:
        LOGGER.warning("Retrieval failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Retriever unavailable") from exc
    debug_payload = _retrieval_debug_payload(documents)
    if payload.include_content:
        for item, document in zip(debug_payload, documents, strict=True):
            item["content"] = document.page_content
    return RetrieveResponse(
        request_id=_request_id(request),
        data=RetrieveData(
            retrieval_backend=getattr(retriever, "active_backend", "unknown"),
            retrieval_debug=debug_payload,
        ),
    )


@app.post(
    "/v1/retrieve",
    response_model=RetrieveResponse,
    tags=["retrieval"],
    dependencies=[Depends(require_api_key)],
)
async def retrieve_v1(request: Request, payload: RetrieveRequest) -> RetrieveResponse:
    return await _retrieve_impl(request, payload)


@app.post(
    "/retrieve",
    response_model=RetrieveResponse,
    tags=["compatibility"],
    dependencies=[Depends(require_api_key)],
)
async def retrieve_compatibility(request: Request, payload: RetrieveRequest) -> RetrieveResponse:
    return await _retrieve_impl(request, payload)


@app.post("/feedback", tags=["compatibility"], dependencies=[Depends(require_api_key)])
@app.post(
    "/v1/feedback",
    tags=["feedback"],
    dependencies=[Depends(require_api_key)],
)
async def submit_feedback(payload: FeedbackRequest) -> dict[str, Any]:
    if payload.request_id.startswith("web_"):
        raise HTTPException(404, "Unknown request_id")
    if not _env_bool("CHBOT_FEEDBACK_ENABLED", True):
        raise HTTPException(status_code=503, detail="Feedback collection is disabled")
    try:
        record = await run_in_threadpool(
            feedback_store.submit_feedback,
            request_id=payload.request_id,
            rating=payload.rating,
            categories=payload.categories,
            comment=payload.comment,
            expected_answer=payload.expected_answer,
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail="Unknown request_id; submit feedback for a recorded chat response",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "success", "data": record}


@app.get(
    "/v1/feedback/stats",
    tags=["feedback"],
    dependencies=[Depends(require_api_key)],
)
async def feedback_stats() -> dict[str, Any]:
    data = await run_in_threadpool(feedback_store.stats)
    return {"status": "success", "data": data}


@app.get(
    "/v1/feedback/export",
    tags=["feedback"],
    dependencies=[Depends(require_api_key)],
)
async def export_feedback(
    x_feedback_export_key: str | None = Header(default=None),
    limit: int = Query(default=1000, ge=1, le=10000),
) -> dict[str, Any]:
    api_key = os.getenv("CHBOT_API_KEY", "").strip()
    reviewer_key = os.getenv("CHBOT_FEEDBACK_EXPORT_KEY", "").strip()
    if (
        not api_key
        or not reviewer_key
        or api_key == reviewer_key
        or not hmac.compare_digest((x_feedback_export_key or "").encode(), reviewer_key.encode())
    ):
        raise HTTPException(403, "A dedicated feedback export key is required")
    records = await run_in_threadpool(feedback_store.export, limit=limit)
    return {
        "status": "success",
        "data": {"count": len(records), "records": records},
    }
