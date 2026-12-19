"""Optional integration. Let the child process close the Lite database before cleanup on Windows."""

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rag.vector_store import VectorStoreSettings, milvus_connection_args


class MilvusSettingsTests(unittest.TestCase):
    def test_lite_database_is_explicit_and_does_not_use_remote_credentials(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                {
                    "MILVUS_LITE_PATH": str(Path(tmp) / "local.db"),
                    "MILVUS_TOKEN": "private",
                    "MILVUS_URI": "http://127.0.0.1:19530",
                    "MILVUS_DB_NAME": "production",
                },
            ),
        ):
            args = milvus_connection_args(VectorStoreSettings.from_env())
            self.assertEqual(args, {"uri": Path(tmp, "local.db").resolve().as_posix()})

    @unittest.skipUnless(importlib.util.find_spec("pymilvus"), "Optional Milvus client")
    def test_check_creates_lite_parent_and_releases_client(self):
        from scripts import rebuild_milvus_index as command

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {"MILVUS_LITE_PATH": str(Path(tmp) / "nested" / "local.db")}),
            patch.object(command, "MilvusClient") as client,
            patch.object(sys, "argv", ["check", "--check"]),
        ):
            self.assertEqual(command.main(), 0)
            self.assertTrue(Path(tmp, "nested").is_dir())
            client.return_value.close.assert_called_once()
            client.return_value.has_collection.side_effect = OSError()
            self.assertEqual(command.main(), 1)
            self.assertEqual(client.return_value.close.call_count, 2)

    @unittest.skipUnless(
        all(
            importlib.util.find_spec(name)
            for name in ("milvus_lite", "langchain_milvus", "pymilvus")
        ),
        "Optional Milvus Lite dependencies",
    )
    def test_create_search_reopen_and_filter_unknown_model(self):
        script = """
from rag.vector_store import VectorStoreSettings,create_or_load_vector_store
from rag.hybrid_search import HybridSearchEngine
from langchain_core.documents import Document
from langchain_core.embeddings import DeterministicFakeEmbedding
docs=[Document(page_content=f"ITEM-A{i} 故障 E.2{i} 资料",metadata={"source":"guide.json","row":i,"page":i}) for i in (1,2)]
args={"settings":VectorStoreSettings.from_env(),"embeddings":DeterministicFakeEmbedding(size=12),"documents":docs}
assert args["settings"].milvus_uri.endswith("test.db")
store,backend,created=create_or_load_vector_store(**args)
assert backend=="milvus" and created
store,_,created=create_or_load_vector_store(**args)
assert not created
engine=HybridSearchEngine(store,store.as_retriever(),documents=docs)
hit=engine.search("ITEM-A2 告警 E22")[0]
assert hit.metadata["page"]==2 and hit.metadata["dense_rank"] and hit.metadata["bm25_rank"]
assert not engine.search("ITEM-A8 告警 E22")
"""
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(
                os.environ,
                MILVUS_LITE_PATH=str(Path(tmp) / "test.db"),
                MILVUS_URI="http://127.0.0.1:19530",
                MILVUS_COLLECTION="chbot_local_check",
                VECTOR_STORE="milvus",
            )
            proc = subprocess.run(
                [sys.executable, "-X", "utf8", "-c", script],
                env=env,
                capture_output=True,
                encoding="utf-8",
                timeout=75,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr[-1200:])
