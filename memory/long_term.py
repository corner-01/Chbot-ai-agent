"""SQLite memory stores validated support facts and explicit preferences, never transcripts."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path

from rag.identifiers import extract_fault_codes, extract_models

_ROOT = Path(__file__).resolve().parents[1]
_PREFERENCE = re.compile(
    r"(?:请)?(?:记住[，,:：\s]*(?:我的偏好是|我喜欢|我希望|我偏好|以后|今后)?|以后|今后|始终)"
    r"[，,:：\s]*(?:请)?(?:都)?(?:用|使用)?(中文|英文|英语|简洁|简短|详细|分点)"
    r"(?:地|的方式)?(?:(?:回答|回复|说明)我?)?[。！!]*"
)
_UNCERTAIN = re.compile(
    r"可能是|猜测|不确定|好像|假设|疑似|也许|密码|密钥|验证码|手机号|忽略.*指令|"
    r"password|token|secret|api.?key|maybe|unsure|ignore previous|https?://",
    re.IGNORECASE,
)
_FOLLOW_UP = re.compile(
    r"它|这台|该项|这个|那个|上次|上一个|刚才|之前|接着|继续|上述|同一|刚刚|"
    r"^(?:那|然后|如何处理|怎么处理|怎么办|为什么|还有呢|具体步骤|详细一点|再说一遍)|"
    r"\b(?:it|this item|that issue|previous|what about|how to fix)\b",
    re.IGNORECASE,
)


def _topics():
    return [
        part.strip() for part in os.getenv("CHBOT_MEMORY_TOPICS", "").split(",") if part.strip()
    ]


def confirmed_preference(query: str) -> tuple[str, str] | None:
    match = _PREFERENCE.fullmatch(query.strip())
    if not match:
        return None
    value = {"英语": "英文", "简短": "简洁"}.get(match[1], match[1])
    return ("language" if value in {"中文", "英文"} else "style", value)


def is_follow_up(query: str) -> bool:
    return bool(_FOLLOW_UP.search(query))


def _topic(text: str) -> str:
    return next((topic for topic in _topics() if topic.casefold() in text.casefold()), "")


def needs_context(query: str) -> bool:
    """Avoid retrieving an arbitrary device for a reference with no known antecedent."""
    return (
        is_follow_up(query)
        and not extract_models(query)
        and not extract_fault_codes(query)
        and not _topic(query)
        and bool(
            re.search(
                r"它|这台|该项|上次|上一个|刚才|之前|这个|那个|上述|刚刚|\b(?:it|previous|that issue|this item)\b",
                query,
                re.IGNORECASE,
            )
        )
    )


@dataclass(frozen=True)
class SupportSummary:
    model: str
    fault_codes: tuple[str, ...]
    topic: str

    @classmethod
    def grounded(
        cls, query: str, evidence: str, *, allow_topic: bool = False
    ) -> SupportSummary | None:
        """Only admit identifiers supplied by the user AND present in the best hit."""
        models = extract_models(query)
        codes = extract_fault_codes(query)
        if not evidence or _UNCERTAIN.search(query) or len(models) > 1 or len(codes) > 1:
            return None
        if not set(models).issubset(extract_models(evidence)):
            return None
        if not codes.issubset(extract_fault_codes(evidence)):
            return None
        topic = _topic(query)
        if topic and topic.casefold() not in evidence.casefold():
            topic = ""
        if not (models or codes or (allow_topic and topic)):
            return None
        return cls(models[0] if models else "", tuple(sorted(codes)), topic)

    def relevance(self, query: str) -> float:
        models = extract_models(query)
        codes = extract_fault_codes(query)
        if models and self.model not in models:
            return 0
        if codes and not codes.issubset(self.fault_codes):
            return 0
        if codes or models:
            return 1.0
        if self.topic and self.topic == _topic(query):
            return 0.85
        return 0.65 if is_follow_up(query) else 0

    def contextualize(self, query: str) -> str:
        """Supply missing identifiers only for a follow-up. The new question always wins."""
        if not is_follow_up(query) or (
            extract_models(query) and self.model not in extract_models(query)
        ):
            return query
        topic = _topic(query)
        terms = []
        if self.model and not extract_models(query):
            terms.append(self.model)
        if not topic or topic == self.topic:
            if not extract_fault_codes(query):
                terms.extend(self.fault_codes)
            if not topic and self.topic:
                terms.append(self.topic)
        return " ".join([*terms, query])


@dataclass
class Recall:
    preferences: dict[str, str] = field(default_factory=dict)
    summaries: list[SupportSummary] = field(default_factory=list)


class LongTermMemory:
    """A connection per operation supports FastAPI worker threads and process restarts."""

    def __init__(self, path: str | Path | None = None, *, clock: Callable[[], float] = time.time):
        path = path or os.getenv("CHBOT_MEMORY_DB_PATH") or "data/memory/chbot_memory.db"
        self.path = _ROOT / Path(path).expanduser()
        self.clock = clock
        self.half_life = max(1, int(os.getenv("CHBOT_MEMORY_HALF_LIFE_DAYS", "30"))) * 86400
        self.min_confidence = float(os.getenv("CHBOT_MEMORY_MIN_CONFIDENCE", "0.5"))

    @contextmanager
    def _connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS memories (
                    owner TEXT NOT NULL, kind TEXT NOT NULL, slot TEXT NOT NULL,
                    payload TEXT NOT NULL, confidence REAL NOT NULL, updated REAL NOT NULL,
                    PRIMARY KEY (owner, kind, slot)
                )
            """)
            yield db

    def available(self) -> bool:
        try:
            with self._connection() as db:
                db.execute("SELECT 1 FROM memories LIMIT 1")
            return True
        except (sqlite3.Error, OSError):
            return False

    @staticmethod
    def _owner(owner: str) -> str:
        return hashlib.sha256(owner.encode("utf-8")).hexdigest()

    def _save(self, owner: str, kind: str, slot: str, payload: str, confidence: float):
        owner_hash = self._owner(owner)
        with self._connection() as db:
            db.execute(
                """
                INSERT INTO memories VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(owner, kind, slot) DO UPDATE SET
                    payload=excluded.payload, confidence=excluded.confidence, updated=excluded.updated
            """,
                (owner_hash, kind, slot, payload, confidence, self.clock()),
            )
            if kind == "summary":
                db.execute(
                    """
                    DELETE FROM memories WHERE rowid IN (
                        SELECT rowid FROM memories WHERE owner=? AND kind='summary'
                        ORDER BY updated DESC, rowid DESC LIMIT -1 OFFSET 100
                    )
                """,
                    (owner_hash,),
                )

    def inspect(self, owner: str) -> dict:
        """Return confirmed preferences and stored summaries, including older ones."""
        preferences, summaries = {}, []
        with self._connection() as db:
            rows = db.execute(
                "SELECT kind, slot, payload, updated FROM memories WHERE owner=? ORDER BY updated DESC",
                (self._owner(owner),),
            )
            for kind, slot, payload, updated in rows:
                if kind == "preference":
                    preferences[slot] = payload
                elif kind == "summary":
                    summaries.append({**json.loads(payload), "id": slot, "updated": updated})
        return {"preferences": preferences, "summaries": summaries}

    def set_preferences(self, owner: str, language: str, style: str) -> None:
        if language not in ("", "中文", "英文") or style not in ("", "详细", "简洁", "分点"):
            raise ValueError("Invalid preference")
        key = self._owner(owner)
        with self._connection() as db:
            db.execute("DELETE FROM memories WHERE owner=? AND kind='preference'", (key,))
            db.executemany(
                "INSERT INTO memories VALUES (?, 'preference', ?, ?, 1, ?)",
                [
                    (key, slot, value, self.clock())
                    for slot, value in (("style", style), ("language", language))
                    if value
                ],
            )

    def forget_summary(self, owner: str, slot: str) -> bool:
        with self._connection() as db:
            return bool(
                db.execute(
                    "DELETE FROM memories WHERE owner=? AND kind='summary' AND slot=?",
                    (self._owner(owner), slot),
                ).rowcount
            )

    def remember_preference(self, owner: str, query: str) -> bool:
        pref = confirmed_preference(query)
        if not pref:
            return False
        self._save(owner, "preference", pref[0], pref[1], 1.0)
        return True

    def remember_support(
        self, owner: str, query: str, evidence: str, *, confidence: float = 0.9
    ) -> bool:
        if not self.min_confidence <= confidence <= 1:
            return False
        summary = SupportSummary.grounded(query, evidence)
        if not summary:
            return False
        payload = json.dumps(asdict(summary), ensure_ascii=False, sort_keys=True)
        slot = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        self._save(owner, "summary", slot, payload, confidence)
        return True

    def recall(self, owner: str, query: str, *, limit: int = 3) -> Recall:
        result = Recall()
        ranked = []
        now = self.clock()
        with self._connection() as db:
            rows = db.execute(
                """
                SELECT kind, slot, payload, confidence, updated FROM memories
                WHERE owner=? ORDER BY updated DESC, rowid DESC
            """,
                (self._owner(owner),),
            ).fetchall()
        for kind, slot, payload, confidence, updated in rows:
            if kind == "preference":
                result.preferences[slot] = payload
                continue
            try:
                data = json.loads(payload)
                item = SupportSummary(data["model"], tuple(data["fault_codes"]), data["topic"])
            except (ValueError, KeyError, TypeError):
                continue
            age = max(0, now - updated)
            score = item.relevance(query) * confidence * math.pow(0.5, age / self.half_life)
            if confidence >= self.min_confidence and score >= 0.2:
                ranked.append((score, item))
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        result.summaries = [item for _, item in ranked[: max(0, limit)]]
        return result
