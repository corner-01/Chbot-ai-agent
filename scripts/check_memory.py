"""Exercise the graph with synthetic evidence. No inference, Milvus or private data."""

import argparse
import json
import sqlite3
import tempfile
import uuid
from contextlib import closing
from pathlib import Path

from langchain_core.documents import Document

from app.agent import Chatbot
from memory.long_term import LongTermMemory
from memory.redis_history import RedisChatHistory, create_redis_client
from rag.hybrid_search import BM25Index


class OfflineModel:
    def stream(self, _prompt):
        raise RuntimeError("The demo must use the matching standard answer without inference")


class DemoCatalog:
    def __init__(self):
        self.queries = []
        self.index = BM25Index(
            [
                Document(
                    page_content="问题：ITEM-DEMO-1 故障 E.20\n答案：这是演示记录，请以正式资料为准。",
                    metadata={"source": "demo", "page": 1, "reranker_score": 1.0},
                )
            ]
        )

    def invoke(self, query):
        self.queries.append(query)
        if "ITEM-DEMO-1" in query and "E.20" in query:
            return self.index.search(query, top_k=1)
        return []


def check_memory(client):
    catalog = DemoCatalog()
    session = f"check-{uuid.uuid4().hex}"
    history = RedisChatHistory(session, client=client, ttl_seconds=60)
    with tempfile.TemporaryDirectory() as tmp:
        database = Path(tmp) / "demo.db"

        def turn(query, path):
            bot = Chatbot(
                session,
                retriever=catalog,
                model=OfflineModel(),
                history=RedisChatHistory(session, client=client, ttl_seconds=60),
                long_term=LongTermMemory(path),
            )
            result = bot.run(query)
            if result["handoff"] or not result["citations"] or result["memory_warning"]:
                raise RuntimeError(f"Memory check failed: {query}")
            print(f"{query}  ->  {catalog.queries[-1]}")

        try:
            turn("ITEM-DEMO-1 故障 E.20", database)
            ttl = client.ttl(history.redis_key)
            messages = len(history.messages)
            if not 0 < ttl <= 60 or messages != 2:
                raise RuntimeError("Missing Redis turn or TTL")
            with closing(sqlite3.connect(database)) as db:
                rows = db.execute("SELECT payload FROM memories WHERE kind='summary'").fetchall()
            if len(rows) != 1:
                raise RuntimeError("Expected one structured summary in the demo database")
            summary = json.loads(rows[0][0])
            # An empty secondary database forces the second turn to rely on Redis.
            turn("它怎么处理？", Path(tmp) / "empty.db")
            if not history.clear_session() or history.messages:
                raise RuntimeError("Could not reset the demo session")
            turn("上次那个故障呢？", database)
            return {
                "short_term": "redis",
                "messages_after_first_turn": messages,
                "ttl_seconds": ttl,
                "long_term": "sqlite",
                "summary": summary,
                "queries": catalog.queries,
            }
        finally:
            history.clear_session()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--redis", action="store_true", help="Use configured Redis instead of fakeredis"
    )
    args = parser.parse_args()
    if args.redis:
        redis = create_redis_client()
        if redis is None:
            parser.error("Set CHBOT_REDIS_ENABLED=true")
    else:
        from fakeredis import FakeRedis

        redis = FakeRedis(decode_responses=True)
    print("Redis" if args.redis else "fakeredis", "+ LangGraph + SQLite")
    with redis:
        print(json.dumps(check_memory(redis), ensure_ascii=False, indent=2))
