"""Exercise paired scoring without reading local settings or contacting a model."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from evaluation import score_answer_ab as scoring


def rating(score, hallucination=False):
    return json.dumps(
        {
            "correctness": score,
            "completeness": score,
            "relevance": score,
            "hallucination": hallucination,
        }
    )


class AnswerJudgeTests(unittest.TestCase):
    def test_model_recall_uses_retrieval_identifiers(self):
        scores = scoring.deterministic_scores("适配DEMO-X1和ITEM-A1", "demo-x1、ITEM-A10")
        self.assertEqual(scores["model_code_recall"], 0.5)
        self.assertIsNone(scoring.deterministic_scores("状态", "状态")["model_code_recall"])

    def test_measurement_recall_preserves_unit_and_sign(self):
        for expected, wrong in (("10 kWh", "10 kW"), ("100 Ah", "100 A"), ("-5 °C", "5 °C")):
            with self.subTest(expected=expected):
                self.assertEqual(
                    scoring.deterministic_scores(expected, wrong)["number_unit_recall"], 0
                )
                exact = scoring.deterministic_scores(expected, expected.replace(" ", ""))
                self.assertEqual(exact["number_unit_recall"], 1)

    def evaluate(self, *responses):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "examples.jsonl"
            output = Path(folder) / "report.json"
            rows = []
            for i in range(len(responses) // 2):
                arm = {"answer": "A", "wall_seconds": 1 + 2 * i}
                row = {"name": f"q{i}", "query": "Q", "reference": "A", "baseline": arm, "rag": arm}
                rows.append(json.dumps(row))
            source.write_text("\n".join(rows), encoding="utf-8")
            argv = ["score", "--input", str(source), "--output", str(output)]
            replies = [{"response": value} if value is not None else None for value in responses]
            with (
                patch.object(sys, "argv", argv),
                patch.object(scoring, "load_dotenv"),
                patch.object(scoring, "post_json", side_effect=replies),
                redirect_stdout(io.StringIO()) as log,
            ):
                code = scoring.main()
            report = output.read_text(encoding="utf-8")
            self.assertNotIn("private-marker", log.getvalue() + report)
            return code, json.loads(report)

    def test_invalid_baseline_cannot_award_a_win_or_count_as_hallucination(self):
        code, report = self.evaluate("private-marker", rating(5))
        self.assertNotEqual(code, 0)
        self.assertEqual(report["status"], "INCOMPLETE")
        self.assertEqual(report["judge_parse_failures"], 1)
        self.assertEqual(report["valid_pairs"], 0)
        self.assertIsNone(report["baseline"]["hallucination_rate"])
        self.assertIsNone(report["rag"]["semantic_pass_rate"])
        self.assertIsNone(report["delta"]["average_correctness"])

    def test_invalid_rag_excludes_pair_from_semantics_but_keeps_runtime(self):
        code, report = self.evaluate(rating(3), rating(5), rating(1, True), rating(5, None))
        self.assertNotEqual(code, 0)
        self.assertEqual(report["status"], "INCOMPLETE")
        self.assertEqual(report["valid_pairs"], 1)
        self.assertEqual(report["baseline"]["average_correctness"], 3)
        self.assertEqual(report["baseline"]["hallucination_rate"], 0)
        self.assertEqual(report["rag"]["average_correctness"], 5)
        self.assertEqual(report["rag"]["average_generation_seconds"], 2)
        self.assertTrue(all(value is None for value in report["checks"].values()))

    def test_invalid_score_types_are_unscored(self):
        code, report = self.evaluate(rating(None), rating(4.5), rating(True), rating(6))
        self.assertNotEqual(code, 0)
        self.assertEqual(report["judge_parse_failures"], 4)
        self.assertEqual(report["valid_pairs"], 0)

    def test_malformed_envelope_and_extra_fields_do_not_corrupt_report(self):
        extra = dict(json.loads(rating(5)), token_f1=9, note="private-marker")
        code, report = self.evaluate(None, json.dumps(extra))
        self.assertNotEqual(code, 0)
        self.assertEqual(report["status"], "INCOMPLETE")
        self.assertEqual(report["rag"]["average_token_f1"], 1)

    def test_complete_pairs_keep_existing_thresholds(self):
        code, report = self.evaluate(rating(3), rating("4", "false"))
        self.assertEqual((code, report["status"]), (0, "PASS"))
        self.assertEqual(report["delta"]["semantic_pass_rate"], 1)
        code, report = self.evaluate(rating(4), rating(4))
        self.assertEqual((code, report["status"]), (1, "FAIL"))
