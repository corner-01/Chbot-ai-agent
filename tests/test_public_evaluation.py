"""Public evaluation fixtures stay small, independent and reproducible."""

import json
import tempfile
import unittest
from pathlib import Path

from evaluation.public_benchmark import answer_result, load_public, retrieval_stats
from evaluation.synthetic import write_suite


class PublicEvaluationTests(unittest.TestCase):
    def test_public_suite(self):
        corpus, retrieval, answers = load_public()
        self.assertEqual((len(corpus), len(retrieval), len(answers)), (30, 80, 60))
        self.assertEqual(sum(bool(c.get("expect_empty")) for c in retrieval), 20)
        cases = retrieval + answers
        for key in ("name", "query"):
            self.assertEqual(len({c[key] for c in cases}), len(cases))
        for c in cases:
            if c.get("expect_empty"):
                continue
            self.assertEqual(c["expected_source"], "handbook.json")
            row = corpus[c["expected_row"] - 1]
            self.assertNotEqual(c["query"], row["instruction"])
            if "reference" in c:
                self.assertTrue(c["reference"])
                self.assertGreaterEqual(len(c["facts"]), 2)
                self.assertTrue(all(f in row["output"] for f in c["facts"]))

    def test_synthetic_generation_never_reads_or_replaces_existing_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "test"
            write_suite(dest)
            self.assertEqual(
                load_public(),
                tuple(
                    json.loads((dest / name).read_text(encoding="utf-8"))
                    if name.startswith("knowledge/")
                    else json.loads((dest / name).read_text(encoding="utf-8"))["cases"]
                    for name in ("knowledge/handbook.json", "retrieval.json", "answers.json")
                ),
            )
            (dest / "answers.json").write_text("existing", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                write_suite(dest)
            self.assertEqual((dest / "answers.json").read_text(encoding="utf-8"), "existing")
            self.assertNotIn("existing", str(load_public()))

    def test_rank_metrics_exclude_unanswerable_questions(self):
        report = retrieval_stats([1, 2, 0, 0], [True, False])
        self.assertEqual(report["recall_at_1"], 0.25)
        self.assertEqual(report["recall_at_2"], 0.5)
        self.assertEqual(report["mrr"], 0.375)
        self.assertEqual(report["no_answer_accuracy"], 0.5)

    def test_fact_matches_without_right_source_or_with_handoff_do_not_pass(self):
        case = {"facts": ["设备", "时间"], "expected_source": "handbook.json", "expected_row": 1}
        hit = {"source": "handbook.json", "row": 1}
        self.assertTrue(answer_result(case, "设备时间", [hit], False)["passed"])
        self.assertFalse(answer_result(case, "设备时间", [hit], True)["passed"])
        self.assertFalse(answer_result(case, "设备时间", [dict(hit, row=2)], False)["passed"])
        self.assertEqual(answer_result(case, "设备", [hit], False)["missing"], ["时间"])
