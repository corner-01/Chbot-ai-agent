"""One compiled LangGraph, one fresh state per turn. No model-generated tool syntax."""

from __future__ import annotations

import logging
import math
import os
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypedDict

import httpx
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, BaseMessage
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from app.answers import extract_standard_answer, knowledge_chunks, source_references
from app.general_tools import run_tool, select_tool
from app.providers import build_chat_model, provider_name
from app.skill_policy import SkillError, SkillPolicy
from app.skills import Skill, SkillRegistry
from memory.long_term import (
    LongTermMemory,
    Recall,
    SupportSummary,
    confirmed_preference,
    is_follow_up,
    needs_context,
)
from memory.redis_history import RedisChatHistory
from rag.identifiers import extract_fault_codes, extract_models
from rag.knowledge_retriever import get_knowledge_retriever

LOG = logging.getLogger(__name__)
_HANDOFF = re.compile(r"转人工|找人工|人工客服|human agent", re.IGNORECASE)
_GREETING = re.compile(
    r"(?:你好|您好|你好[，,\s]*chbot|在吗|你是谁|hi|hello|谢谢|谢谢你)[！!？?。]*", re.IGNORECASE
)
_AUTO = object()
ImageInput = tuple[bytes, str]


@dataclass(frozen=True)
class AgentContext:
    owner: str
    history: RedisChatHistory
    memory: LongTermMemory
    retriever: Any
    model: Any
    vision: Callable[[ImageInput, str], dict]
    skills: SkillRegistry


class AgentState(TypedDict, total=False):
    """Only this turn's inputs, routing decisions, selected memories, evidence and answer."""

    request_id: str
    query: str
    image: ImageInput
    history: list[BaseMessage]
    recall: Recall
    intent: str
    requested_skill: str
    activated: Skill
    route: str
    tool: tuple[str, str]
    retrieval_query: str
    documents: list[Document]
    output: str
    handoff: bool
    error_code: str
    memory_warning: bool


def _read_memory(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
    ctx = runtime.context
    history = ctx.history.messages
    update = {"history": history, "memory_warning": ctx.history.degraded}
    try:
        update["recall"] = ctx.memory.recall(ctx.owner, state["query"])
    except (sqlite3.Error, OSError):
        LOG.warning("Long-term memory read unavailable")
        update.update(recall=Recall(), memory_warning=True)
    return update


def _follow_up_query(state: AgentState) -> str:
    query = state["query"]
    if not is_follow_up(query):
        return query
    for message in reversed(state["history"]):
        if not isinstance(message, AIMessage):
            continue
        context = message.additional_kwargs.get("support_context")
        if isinstance(context, str) and context:
            # A recent unresolved device question must not pick up an older model.
            recent = SupportSummary.grounded(context, context, allow_topic=True)
            return recent.contextualize(query) if recent else query
    summaries = state["recall"].summaries
    if summaries:
        return summaries[0].contextualize(query)
    return query


def _intent(state: AgentState) -> dict:
    query = state["query"]
    try:
        SkillPolicy.current().check_input(query)
    except SkillError as exc:
        return {"intent": "handoff", "error_code": exc.code}
    if _HANDOFF.search(query):
        return {"intent": "handoff", "error_code": "HUMAN_REQUIRED"}
    command = re.fullmatch(r"/(\S+)(?:\s+(.*))?", query, re.S)
    if command:
        if state.get("requested_skill") and state["requested_skill"] != command[1]:
            return {"intent": "handoff", "error_code": "SKILL_INPUT"}
        return {"intent": "read_memory", "requested_skill": command[1], "query": command[2] or ""}
    if state.get("image") or state.get("requested_skill"):
        return {"intent": "read_memory"}
    if confirmed_preference(query):
        return {"intent": "preference"}
    if _GREETING.fullmatch(query):
        return {"intent": "answer", "output": "你好，请输入你的问题。"}
    return {"intent": "read_memory"}


def _activate_skill(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
    registry = runtime.context.skills
    query = state["query"]
    requested = state.get("requested_skill")
    visual = _from_vision(state)
    tool = None if visual else select_tool(query)
    local_tool = tool and tool[0] in {"time", "calculator"}
    resolved = query if local_tool or visual else _follow_up_query(state)
    product = bool(extract_models(resolved) or extract_fault_codes(resolved))
    try:
        if visual:
            name = "image-diagnosis"
        elif local_tool or (tool and not product and not is_follow_up(query)):
            name = {
                "time": "current-time",
                "calculator": "calculator",
                "search": "web-search",
                "weather": "weather",
            }[tool[0]]
        else:
            if not requested and (
                (resolved == query and needs_context(query))
                or (resolved == query and is_follow_up(query) and not product)
            ):
                return {
                    "route": "answer",
                    "output": "请补充问题的上下文。",
                }
            name = registry.match(resolved) or registry.knowledge_route(resolved)
        selected = requested or name
        if selected != name and (visual or tool or product):
            registry.check(name)
        activated = registry.activate(selected)
        handler = activated.spec.handler
        if visual and handler != "image":
            raise SkillError("SKILL_INPUT")
        update = {"activated": activated}
        if handler == "guide":
            return {**update, "route": "answer", "output": activated.public_text}
        if handler == "image":
            if state.get("image"):
                return {**update, "route": "image_diagnosis"}
            if not visual:
                raise SkillError("SKILL_INPUT")
            # Standalone vision forwards the already fused evidence to /v1/chat.
            registry.guard_retrieval(query)
            return {**update, "route": "retrieve", "retrieval_query": query}
        if handler == "knowledge":
            if not query:
                raise SkillError("SKILL_INPUT")
            registry.guard_retrieval(resolved)
            return {**update, "route": "retrieve", "retrieval_query": resolved}
        if not tool and requested:
            if handler == "time" and not query:
                tool = ("time", "")
            elif handler == "weather" and re.fullmatch(r"[\u4e00-\u9fffA-Za-z ]{1,32}", query):
                tool = ("weather", query)
            elif handler == "search" and 1 <= len(query) <= 250:
                tool = ("search", query)
        if (
            not tool
            or handler != tool[0]
            or (handler in {"search", "weather"} and (product or is_follow_up(query)))
        ):
            raise SkillError("SKILL_INPUT")
        return {**update, "route": "tools", "tool": tool}
    except SkillError as exc:
        return {"route": "handoff", "error_code": exc.code}


def _preference(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
    ctx = runtime.context
    try:
        if ctx.memory.remember_preference(ctx.owner, state["query"]):
            return {"output": "已记住你的回答偏好。"}
    except (sqlite3.Error, OSError):
        LOG.warning("Preference write unavailable")
    return {
        "output": "暂时无法保存偏好，请稍后重试。",
        "error_code": "MEMORY_UNAVAILABLE",
        "memory_warning": True,
    }


def _extract_image(image: ImageInput, question: str) -> dict:
    key = os.getenv("VISION_API_KEY", "")
    url = os.getenv("VISION_API_BASE_URL", "http://127.0.0.1:8011").rstrip("/")
    response = httpx.post(
        f"{url}/v1/evidence",
        files={"image": ("device", image[0], image[1])},
        data={"question": question},
        headers={"X-API-Key": key} if key else {},
        timeout=float(os.getenv("VISION_REQUEST_TIMEOUT_SECONDS", "120")),
        trust_env=False,
    )
    response.raise_for_status()
    return response.json()["data"]["fusion"]


def _image_diagnosis(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
    try:
        evidence = runtime.context.vision(state["image"], state["query"])
        query = evidence["retrieval_query"]
        if (
            evidence["retrieval_allowed"] is not True
            or evidence.get("conflicts")
            or not isinstance(query, str)
            or not query.strip()
            or len(extract_models(query)) > 1
            or len(extract_fault_codes(query)) > 1
        ):
            return {"error_code": "IMAGE_UNVERIFIED"}
        runtime.context.skills.guard_retrieval(query)
        return {"retrieval_query": query}
    except SkillError as exc:
        return {"error_code": exc.code}
    except (httpx.TimeoutException, TimeoutError):
        return {"error_code": "TOOL_TIMEOUT"}
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return {"error_code": "VISION_UNAVAILABLE"}


def _from_vision(state: AgentState) -> bool:
    # The standalone /v1/diagnose workflow forwards its fused evidence as text.
    return bool(state.get("image") or re.search(r"(?:^|\|\s*)image_type=", state["query"]))


def _retrieve(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
    retriever = runtime.context.retriever
    if retriever is None:
        return {"error_code": "RETRIEVER_UNAVAILABLE"}
    try:
        documents = [
            doc for doc in retriever.invoke(state["retrieval_query"]) if doc.page_content.strip()
        ]
    except (TimeoutError, httpx.TimeoutException):
        return {"error_code": "TOOL_TIMEOUT"}
    except Exception as exc:  # noqa: BLE001 - vector store and local inference errors differ
        LOG.warning("Retrieval failed (%s)", type(exc).__name__)
        return {"error_code": "RETRIEVER_UNAVAILABLE"}
    if not documents:
        return {"error_code": "NO_EVIDENCE"}
    if _from_vision(state):
        # Even a fallback retriever must corroborate all device identifiers.
        models = set(extract_models(state["retrieval_query"]))
        codes = extract_fault_codes(state["retrieval_query"])
        documents = [
            doc
            for doc in documents
            if models.issubset(extract_models(doc.page_content))
            and codes.issubset(extract_fault_codes(doc.page_content))
        ]
        if not documents or len(models) > 1 or len(codes) > 1:
            return {"error_code": "IMAGE_UNVERIFIED"}
    return {"documents": documents}


def _tools(state: AgentState) -> dict:
    try:
        return {"output": run_tool(*state["tool"])}
    except PermissionError:
        return {"error_code": "TOOL_DENIED"}
    except (ValueError, ArithmeticError, SyntaxError):
        return {
            "error_code": "SKILL_INPUT" if state["tool"][0] == "calculator" else "TOOL_UNAVAILABLE"
        }
    except (TimeoutError, httpx.TimeoutException):
        return {"error_code": "TOOL_TIMEOUT"}
    except Exception as exc:  # noqa: BLE001 - keep third-party tool errors inside the graph
        LOG.warning("Tool execution failed (%s)", type(exc).__name__)
        return {"error_code": "TOOL_UNAVAILABLE"}


def _handoff(state: AgentState) -> dict:
    messages = {
        "SAFETY": "该请求触发安全策略，请交由人工核实。",
        "HUMAN_REQUIRED": "该请求需要人工确认。",
        "NO_EVIDENCE": "未找到足够的参考资料，暂时无法确认。",
        "IMAGE_UNVERIFIED": "图片信息不足或存在冲突，请补充清晰的图片。",
        "TOOL_DENIED": "当前策略未授权使用这项工具。",
        "SKILL_UNAVAILABLE": "该技能未注册、已停用或暂时无法读取。请在技能列表中重新选择。",
        "SKILL_INPUT": "当前问题与所选技能不匹配。请核对输入内容或使用自动匹配。",
        "SKILL_BLOCKED": "该技能已被管理员禁用，无法执行。",
        "REQUEST_BLOCKED": "此请求超出服务允许的范围。请勿提供密码、密钥等敏感信息。",
        "POLICY_UNAVAILABLE": "暂时无法核对访问策略，本次请求已停止。",
        "TOOL_TIMEOUT": "工具调用超时，请稍后再试。",
    }
    return {
        "handoff": True,
        "output": messages.get(state["error_code"], "服务暂时不可用，请稍后重试。"),
    }


def _answer(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
    if "output" in state:
        runtime.stream_writer(state["output"])
        return {}
    pieces = []
    for piece in knowledge_chunks(
        state["retrieval_query"],
        state["documents"],
        state["recall"].preferences,
        runtime.context.model,
        skill=state.get("activated"),
    ):
        runtime.stream_writer(piece)
        pieces.append(piece)
    text = "".join(pieces)
    if not text.strip():
        raise RuntimeError("Model returned an empty response")
    if re.search(
        r"暂未收录|无法确认|缺乏依据|无法回答|cannot confirm|insufficient evidence",
        text,
        re.IGNORECASE,
    ):
        return {"output": text, "handoff": True, "error_code": "NO_EVIDENCE"}
    return {"output": text}


def _persist(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
    if state.get("error_code") in {
        "REQUEST_BLOCKED",
        "POLICY_UNAVAILABLE",
        "SKILL_BLOCKED",
        "TOOL_DENIED",
        "SKILL_UNAVAILABLE",
        "SKILL_INPUT",
    }:
        return {}
    ctx = runtime.context
    documents = state.get("documents", [])
    context = ""
    update = {}
    if state.get("handoff"):
        context = "unresolved"
    elif documents:
        doc = documents[0]
        context = "unresolved"
        try:
            score = doc.metadata.get("reranker_score")
            confidence = float(score) if score is not None else 0.9
            if math.isfinite(confidence) and confidence >= ctx.memory.min_confidence:
                summary = SupportSummary.grounded(
                    state["retrieval_query"], doc.page_content, allow_topic=True
                )
                if summary:
                    context = " ".join([summary.model, *summary.fault_codes, summary.topic]).strip()
                # Never reinforce inferred identifiers, OCR or model-generated facts.
                if not _from_vision(state):
                    ctx.memory.remember_support(
                        ctx.owner,
                        state["query"],
                        doc.page_content,
                        confidence=min(1.0, confidence),
                    )
        except (sqlite3.Error, OSError, ValueError, TypeError):
            LOG.warning("Long-term memory write unavailable")
            update["memory_warning"] = True
    ctx.history.add_turn(state["query"], state["output"], context=context)
    if ctx.history.degraded:
        update["memory_warning"] = True
    return update


def _build_graph():
    graph = StateGraph(AgentState, context_schema=AgentContext)
    for name, node in {
        "read_memory": _read_memory,
        "recognize_intent": _intent,
        "activate_skill": _activate_skill,
        "preference": _preference,
        "image_diagnosis": _image_diagnosis,
        "retrieve": _retrieve,
        "tools": _tools,
        "handoff": _handoff,
        "answer": _answer,
        "persist_memory": _persist,
    }.items():
        graph.add_node(name, node)
    graph.add_edge(START, "recognize_intent")
    graph.add_edge("read_memory", "activate_skill")
    graph.add_conditional_edges(
        "recognize_intent",
        lambda s: s["intent"],
        ["read_memory", "preference", "handoff", "answer"],
    )
    graph.add_conditional_edges(
        "activate_skill",
        lambda s: s["route"],
        ["retrieve", "image_diagnosis", "tools", "handoff", "answer"],
    )
    graph.add_conditional_edges(
        "image_diagnosis",
        lambda s: "handoff" if s.get("error_code") else "retrieve",
        ["handoff", "retrieve"],
    )
    for node in ("retrieve", "tools"):
        graph.add_conditional_edges(
            node, lambda s: "handoff" if s.get("error_code") else "answer", ["handoff", "answer"]
        )
    graph.add_edge("preference", "answer")
    graph.add_edge("handoff", "answer")
    graph.add_edge("answer", "persist_memory")
    graph.add_edge("persist_memory", END)
    return graph.compile()


class Chatbot:
    """Backward-compatible synchronous entry point used by FastAPI and local callers."""

    graph = _build_graph()
    _extract_standard_answer = staticmethod(extract_standard_answer)

    def __init__(
        self,
        session_id="default",
        *,
        owner=None,
        history=None,
        long_term=None,
        retriever=_AUTO,
        model=None,
        vision=_extract_image,
        skills=None,
    ):
        self.session_id = session_id
        self.redis_memory = history or RedisChatHistory(session_id)
        self.knowledge_retriever = get_knowledge_retriever() if retriever is _AUTO else retriever
        self.chatmodel = model or build_chat_model()
        self.context = AgentContext(
            owner or f"session:{session_id}",
            self.redis_memory,
            long_term or LongTermMemory(),
            self.knowledge_retriever,
            self.chatmodel,
            vision,
            skills or SkillRegistry(),
        )

    def run(
        self,
        query,
        evaluate_ragas=False,
        ground_truth=None,
        *,
        request_id="",
        image=None,
        skill=None,
        on_delta=None,
    ):
        inputs = {"query": query.strip(), "request_id": request_id}
        if skill:
            inputs["requested_skill"] = skill
        if image is not None:
            inputs["image"] = image
        if on_delta is None:
            state = self.graph.invoke(inputs, context=self.context)
        else:
            for kind, value in self.graph.stream(
                inputs, context=self.context, stream_mode=["custom", "values"]
            ):
                if kind == "custom":
                    on_delta(value)
                else:
                    state = value
        docs = state.get("documents", [])
        sources, citations = source_references(docs)
        result = {
            "output": state["output"],
            "skill": state["activated"].spec.name if state.get("activated") else None,
            "skill_title": state["activated"].spec.title if state.get("activated") else None,
            "sources": sources,
            "citations": citations,
            "handoff": state.get("handoff", False),
            "error_code": state.get("error_code"),
            "memory_warning": state.get("memory_warning", False),
            "_documents": docs,
            "retrieval_backend": getattr(self.knowledge_retriever, "active_backend", None),
            "_rag_contexts": [doc.page_content for doc in docs],
        }
        if evaluate_ragas:
            from rag.evaluator import evaluate_rag_response

            result["ragas"] = evaluate_rag_response(
                query=query,
                retrieved_contexts=result["_rag_contexts"],
                answer=result["output"],
                ground_truth=ground_truth,
                llm=self.chatmodel if provider_name() == "ollama" else None,
                embeddings=getattr(self.knowledge_retriever, "embeddings", None),
            )
        return result
