"""Check or rebuild the chbot Milvus knowledge collection."""

from __future__ import annotations

import argparse
import os
import sys
from contextlib import closing
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv
from pymilvus import MilvusClient

from rag.knowledge_retriever import get_knowledge_retriever
from rag.vector_store import VectorStoreSettings, milvus_connection_args


def client_for(settings: VectorStoreSettings) -> MilvusClient:
    if not settings.milvus_db_name and settings.milvus_uri.endswith(".db"):
        Path(settings.milvus_uri).parent.mkdir(parents=True, exist_ok=True)
    return MilvusClient(**milvus_connection_args(settings))


def main() -> int:
    parser = argparse.ArgumentParser(description="Check or rebuild the chbot Milvus collection.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Only test the connection and show collection status.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Confirm dropping and rebuilding the configured collection.",
    )
    args = parser.parse_args()

    load_dotenv(PROJECT_ROOT / ".env", override=False)
    os.environ["VECTOR_STORE"] = "milvus"
    settings = VectorStoreSettings.from_env()
    try:
        with closing(client_for(settings)) as client:
            exists = bool(client.has_collection(settings.milvus_collection))
            print("Backend:", "Milvus Lite" if settings.milvus_uri.endswith(".db") else "Milvus")
            print(f"Database: {settings.milvus_db_name}")
            print(f"Collection: {settings.milvus_collection}")
            print(f"Collection exists: {exists}")
            if args.check:
                if exists:
                    print(f"Stats: {client.get_collection_stats(settings.milvus_collection)}")
                return 0
    except Exception as exc:
        print(f"[ERROR] Cannot connect to the configured Milvus instance ({type(exc).__name__})")
        print("Check MILVUS_URI, MILVUS_LITE_PATH and your connection settings.")
        return 1

    if not args.yes:
        print("Rebuild not started. Re-run with --yes after checking the settings.")
        return 2

    get_knowledge_retriever(force_rebuild=True, raise_on_error=True)
    with closing(client_for(settings)) as client:
        print(f"Rebuild complete: {client.get_collection_stats(settings.milvus_collection)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
