"""Browser history. Short-term context and long-term facts live in memory/."""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.feedback_store import FeedbackStore

SCHEMA = """
CREATE TABLE IF NOT EXISTS web_sessions (
    owner TEXT PRIMARY KEY,
    expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS web_documents (
    owner TEXT NOT NULL REFERENCES web_sessions(owner),
    name TEXT NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY(owner, name)
);
CREATE TABLE IF NOT EXISTS web_threads (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL REFERENCES web_sessions(owner),
    title TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_web_threads_owner ON web_threads(owner, updated_at DESC);
CREATE TABLE IF NOT EXISTS web_turns (
    request_id TEXT PRIMARY KEY REFERENCES interactions(request_id) ON DELETE CASCADE,
    thread_id TEXT NOT NULL REFERENCES web_threads(id) ON DELETE CASCADE,
    details TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_web_turns_thread ON web_turns(thread_id);
"""


class Conversations:
    """One transaction per mutation, with an owner check on every thread operation."""

    def __init__(self, store: FeedbackStore):
        self.store = store

    def create_session(self, owner: str, seconds: int) -> None:
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO web_sessions VALUES (?, ?)", (owner, int(time.time()) + seconds)
            )

    def session_valid(self, owner: str) -> bool:
        with self.store.connection() as db:
            return bool(
                db.execute(
                    "SELECT 1 FROM web_sessions WHERE owner=? AND expires>?",
                    (owner, int(time.time())),
                ).fetchone()
            )

    def list_threads(self, owner: str) -> list[dict]:
        with self.store.connection() as db:
            rows = db.execute(
                "SELECT id,title,updated_at FROM web_threads WHERE owner=? ORDER BY updated_at DESC",
                (owner,),
            )
            return [dict(row) for row in rows]

    def owns(self, owner: str, thread_id: str) -> bool:
        with self.store.connection() as db:
            return bool(
                db.execute(
                    "SELECT 1 FROM web_threads WHERE owner=? AND id=?", (owner, thread_id)
                ).fetchone()
            )

    def owns_turn(self, owner: str, request_id: str) -> bool:
        with self.store.connection() as db:
            return bool(
                db.execute(
                    """SELECT 1 FROM web_threads t JOIN web_turns m ON t.id=m.thread_id
                   WHERE t.owner=? AND m.request_id=?""",
                    (owner, request_id),
                ).fetchone()
            )

    def append(
        self,
        *,
        owner: str,
        thread_id: str,
        new_thread: bool,
        request_id: str,
        question: str,
        response: dict,
        has_image: bool,
        duration: float,
    ) -> None:
        from app.feedback_store import utc_now

        now = utc_now()
        with self.store.connection() as db:
            if new_thread:
                title = " ".join(question.split())[:48]
                db.execute(
                    "INSERT INTO web_threads VALUES (?, ?, ?, ?)", (thread_id, owner, title, now)
                )
            elif not db.execute(
                "UPDATE web_threads SET updated_at=? WHERE id=? AND owner=?",
                (now, thread_id, owner),
            ).rowcount:
                raise KeyError(thread_id)

            db.execute(
                """INSERT INTO interactions (request_id,session_hash,query,response,sources_json,
                       retrieval_backend,duration_seconds,created_at) VALUES (?,?,?,?,?,?,?,?)""",
                (
                    request_id,
                    self.store._session_hash(thread_id),
                    question,
                    response["response"],
                    json.dumps(response["sources"], ensure_ascii=False),
                    response["retrieval_backend"],
                    duration,
                    now,
                ),
            )
            details = {
                key: response.get(key)
                for key in (
                    "citations",
                    "handoff",
                    "error_code",
                    "memory_warning",
                    "skill",
                    "skill_title",
                )
            }
            details["has_image"] = has_image
            db.execute(
                "INSERT INTO web_turns VALUES (?,?,?)",
                (request_id, thread_id, json.dumps(details, ensure_ascii=False)),
            )

    def get_thread(self, owner: str, thread_id: str) -> dict | None:
        with self.store.connection() as db:
            thread = db.execute(
                "SELECT id,title,updated_at FROM web_threads WHERE id=? AND owner=?",
                (thread_id, owner),
            ).fetchone()
            if not thread:
                return None
            rows = db.execute(
                """SELECT i.request_id,i.query,i.response,i.sources_json,i.retrieval_backend,
                          i.created_at,m.details,f.rating
                   FROM web_turns m JOIN interactions i ON m.request_id=i.request_id
                   LEFT JOIN feedback f ON f.request_id=i.request_id
                   WHERE m.thread_id=? ORDER BY i.rowid""",
                (thread_id,),
            )
            turns = []
            for row in rows:
                turn = dict(row)
                turn["sources"] = json.loads(turn.pop("sources_json"))
                turn.update(json.loads(turn.pop("details")))
                turns.append(turn)
            return {**dict(thread), "turns": turns}

    def rename(self, owner: str, thread_id: str, title: str) -> bool:
        with self.store.connection() as db:
            return bool(
                db.execute(
                    "UPDATE web_threads SET title=? WHERE id=? AND owner=?",
                    (title, thread_id, owner),
                ).rowcount
            )

    def delete(self, owner: str, thread_id: str) -> bool:
        with self.store.connection() as db:
            db.execute(
                """DELETE FROM interactions WHERE request_id IN (
                    SELECT m.request_id FROM web_turns m JOIN web_threads t ON t.id=m.thread_id
                    WHERE t.id=? AND t.owner=?)""",
                (thread_id, owner),
            )
            return bool(
                db.execute(
                    "DELETE FROM web_threads WHERE id=? AND owner=?", (thread_id, owner)
                ).rowcount
            )
