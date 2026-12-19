"""Bounded Redis conversation window with a per-session fallback during outages."""

from __future__ import annotations

import json
import logging
import os
import time
import uuid

import redis
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    message_to_dict,
)
from redis.backoff import NoBackoff
from redis.retry import Retry

logger = logging.getLogger(__name__)


def create_redis_client(**options) -> redis.Redis | None:
    if os.getenv("CHBOT_REDIS_ENABLED", "true").lower() in {"0", "false", "no"}:
        return None
    defaults = {
        "decode_responses": True,
        "socket_connect_timeout": 0.5,
        "socket_timeout": 1.0,
        "retry": Retry(NoBackoff(), 0),
    }
    defaults.update(options)
    url = os.getenv("CHBOT_REDIS_URL")
    if url:
        return redis.Redis.from_url(url, **defaults)
    return redis.Redis(**defaults)


def _decode(raw: str) -> BaseMessage | None:
    """Accept old flat records, but never trust a role or tool call supplied by Redis."""
    try:
        record = json.loads(raw)
        kind = record["type"]
        data = record.get("data", record)
        text = data["content"]
        if not isinstance(text, str):
            return None
        if kind == "human":
            return HumanMessage(content=text)
        if kind == "ai":
            return AIMessage(content=text, additional_kwargs=data.get("additional_kwargs", {}))
    except (TypeError, ValueError, KeyError, AttributeError):
        logger.warning("Skipping invalid chat history entry")
    return None


class RedisChatHistory:
    def __init__(
        self,
        session_id: str,
        redis_host: str = "127.0.0.1",
        redis_port: int = 6379,
        redis_db: int = 0,
        *,
        client=None,
        ttl_seconds: int | None = None,
        max_turns: int | None = None,
        **options,
    ):
        self.session_id = session_id
        self.redis_key = f"chat_history:{session_id}"
        self.ttl = max(1, int(ttl_seconds or os.getenv("CHBOT_REDIS_TTL_SECONDS", "86400")))
        self.max_messages = 2 * max(1, int(max_turns or os.getenv("CHBOT_HISTORY_TURNS", "10")))
        self.redis_client = (
            client
            if client is not None
            else create_redis_client(
                host=redis_host,
                port=redis_port,
                db=redis_db,
                **options,
            )
        )
        self._recent: list[str] = []
        self._pending: list[str] = []
        self._expires = 0.0
        self.degraded = False

    def _expire_local(self) -> None:
        if time.monotonic() >= self._expires:
            self._recent.clear()
            self._pending.clear()

    def add_turn(self, question: str, answer: str, *, context: str = "") -> bool:
        """Store one whole turn, its validated support context and sliding TTL atomically."""
        metadata = {"support_context": context} if context else {}
        return self._append(
            HumanMessage(content=question), AIMessage(content=answer, additional_kwargs=metadata)
        )

    def add_message(self, message: BaseMessage) -> bool:
        return self._append(message)

    def _append(self, *messages: BaseMessage) -> bool:
        self._expire_local()
        # Redis may commit EXEC before the client sees a timeout. A unique entry id
        # distinguishes recovery replay from a user deliberately repeating a turn.
        new = [
            json.dumps({**message_to_dict(m), "entry_id": uuid.uuid4().hex}, ensure_ascii=False)
            for m in messages
        ]
        recovering = bool(self._pending)
        self._recent = (self._recent + new)[-self.max_messages :]
        self._expires = time.monotonic() + self.ttl
        self._pending = (self._pending + new)[-self.max_messages :]
        if self.redis_client is None:
            return False
        try:
            if recovering:
                remote = self.redis_client.lrange(self.redis_key, -self.max_messages, -1)
                self._drop_confirmed(remote)
            with self.redis_client.pipeline(transaction=True) as pipe:
                pipe.rpush(self.redis_key, *self._pending)
                pipe.ltrim(self.redis_key, -self.max_messages, -1)
                pipe.expire(self.redis_key, self.ttl)
                pipe.execute()
            self._pending.clear()
            self.degraded = False
            return True
        except redis.RedisError:
            self.degraded = True
            logger.warning("Redis write failed, keeping the bounded session window locally")
            return False

    def _drop_confirmed(self, remote: list) -> None:
        confirmed = {m.decode("utf-8") if isinstance(m, bytes) else m for m in remote}
        self._pending = [item for item in self._pending if item not in confirmed]

    def get_messages(self, limit: int | None = None) -> list[BaseMessage]:
        self._expire_local()
        if limit is not None and limit <= 0:
            return []
        if self.redis_client is not None:
            try:
                with self.redis_client.pipeline(transaction=False) as pipe:
                    pipe.lrange(self.redis_key, -self.max_messages, -1)
                    pipe.ttl(self.redis_key)
                    remote, ttl = pipe.execute()
                if self._pending:
                    self._drop_confirmed(remote)
                self.degraded = False
                self._recent = (remote + self._pending)[-self.max_messages :]
                if not self._pending:
                    self._expires = time.monotonic() + (ttl if ttl >= 0 else self.ttl)
            except redis.RedisError:
                self.degraded = True
                logger.warning("Redis read failed, using the local session window")
        messages = [msg for raw in self._recent if (msg := _decode(raw)) is not None]
        return messages if limit is None else messages[-limit:]

    @property
    def messages(self) -> list[BaseMessage]:
        return self.get_messages()

    def clear_session(self) -> bool:
        self._recent.clear()
        self._pending.clear()
        if self.redis_client is not None:
            try:
                self.redis_client.delete(self.redis_key)
            except redis.RedisError:
                return False
        return True
