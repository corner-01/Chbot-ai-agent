import json
import tempfile
import unittest
from pathlib import Path

from app.feedback_store import FeedbackStore
from scripts.review_feedback import export_cases


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = FeedbackStore(self.root / "feedback.db")
        self.item = dict(
            request_id="private-request",
            session_id="private-session",
            query="private-query",
            response="private-reply",
            sources=["private-url"],
            retrieval_backend="milvus",
            duration_seconds=0.1,
        )
        self.store.record_interaction(**self.item, evidence={"skill": "knowledge-qa"})
        self.vote = dict(
            request_id="private-request",
            rating="down",
            categories=["事实错误"],
            comment="private-comment",
            expected_answer="private-suggestion",
        )
        self.store.submit_feedback(**self.vote)
        self.case = dict(
            query="示例设备的剩余电量在哪？",
            reference="查看 SOC。",
            expected_source="sample.json",
            expected_row=5,
        )

    def test_no_raw_data_or_unreviewed_feedback_in_export(self):
        out = self.root / "cases.json"
        self.assertEqual(self.store.reviewed_cases(), [])
        self.store.review("private-request", self.case)
        self.assertEqual(self.store.stats()["pending_review_count"], 0)
        self.assertEqual(export_cases(self.store, out), 1)
        data = out.read_text(encoding="utf-8")
        self.assertNotIn("private", data)
        row = json.loads(data)["cases"][0]
        self.assertTrue(row.pop("name"))
        self.assertEqual(row, self.case)
        with self.assertRaises(FileExistsError):
            export_cases(self.store, out)
        self.store.submit_feedback(**self.vote)
        self.assertEqual(self.store.reviewed_cases(), [])
        self.assertEqual(self.store.stats()["pending_review_count"], 1)
        self.store.review("private-request", None)
        self.assertEqual(self.store.stats()["pending_review_count"], 0)
        self.assertEqual(self.store.reviewed_cases(), [])

    def test_review_requires_a_downvote_and_explicit_rewritten_case(self):
        for invalid in (
            {},
            dict(self.case, query=" "),
            dict(self.case, request_id="private"),
            dict(self.case, expected_row=0),
            dict(self.case, expected_source="../internal.txt"),
        ):
            with self.assertRaises(ValueError):
                self.store.review("private-request", invalid)
        self.store.submit_feedback(**dict(self.vote, rating="up"))
        with self.assertRaises(ValueError):
            self.store.review("private-request", self.case)
        self.assertEqual(self.store.reviewed_cases(), [])

    def test_request_ids_cannot_be_reassigned_and_deletion_clears_review(self):
        self.store.review("private-request", self.case)
        with self.assertRaises(ValueError):
            self.store.record_interaction(**dict(self.item, session_id="new", query="changed"))
        self.assertEqual(self.store.export()[0]["query"], "private-query")
        with self.store.connection() as db:
            db.execute("DELETE FROM interactions WHERE request_id=?", ("private-request",))
        self.assertEqual(self.store.reviewed_cases(), [])
