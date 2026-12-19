"""Score answer A/B generations using hard facts and a blinded local judge."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import statistics
import sys
import urllib.request
from collections import Counter
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = Path(__file__).parent / "answer_ab" / "v1" / "generations.jsonl"
DEFAULT_OUTPUT = Path(__file__).parent / "answer_ab" / "v1" / "summary.json"

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(PROJECT_ROOT))

NUMBER_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9])[+−-]?\d+(?:\.\d+)?"
    r"(?:\s*(?:%|KWH|KW|WH|W|AH|A|V|HZ|MM|CM|MS|M|S|°C|℃|P/KWH)(?![A-Za-z]))?",
    flags=re.IGNORECASE,
)
URL_RE = re.compile(r"https?://[^\s\])]+", flags=re.IGNORECASE)
TOKEN_RE = re.compile(r"[A-Za-z0-9._~/-]+|[\u4e00-\u9fff]")

JUDGE_PROMPT = """
Compare the candidate answer against the reference answer. Ignore writing style and wording differences. Evaluate factual correctness, completeness for the user's question, relevance, and unsupported claims. A statement is hallucinated only when it adds a concrete fact that is unsupported by or contradicts the reference.

Return one JSON object only, with this exact schema:
{{"correctness": 1, "completeness": 1, "relevance": 1, "hallucination": false, "reason": "short explanation"}}

Scores are integers from 1 to 5. A score of 4 means essentially correct with only minor omissions. A score of 5 means fully correct.

Question:
{query}

Reference answer:
{reference}

Candidate answer:
{candidate}
"""


def normalize_fact(value: str) -> str:
    return re.sub(r"\s+", "", value).lower().rstrip(".,;:，。；：")


def fact_set(pattern: re.Pattern[str], value: str) -> set[str]:
    return {normalize_fact(match.group(0)) for match in pattern.finditer(value or "")}


def fact_recall(pattern: re.Pattern[str], reference: str, candidate: str) -> float | None:
    expected = fact_set(pattern, reference)
    if not expected:
        return None
    actual = fact_set(pattern, candidate)
    return len(expected & actual) / len(expected)


def tokens(value: str) -> list[str]:
    return [token.lower() for token in TOKEN_RE.findall(value or "")]


def token_f1(reference: str, candidate: str) -> float:
    expected = Counter(tokens(reference))
    actual = Counter(tokens(candidate))
    if not expected or not actual:
        return 0.0
    overlap = sum((expected & actual).values())
    precision = overlap / sum(actual.values())
    recall = overlap / sum(expected.values())
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


def post_json(url: str, payload: dict[str, Any], timeout: int = 600) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def parse_judge_json(value: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", value, flags=re.DOTALL)
    if not match:
        raise ValueError("Judge did not return JSON")
    parsed = json.loads(match.group(0))
    scores = {}
    for key in ("correctness", "completeness", "relevance"):
        score = parsed[key]
        if isinstance(score, str) and score.strip() in {"1", "2", "3", "4", "5"}:
            score = int(score)
        if type(score) is not int or not 1 <= score <= 5:
            raise ValueError(f"Invalid {key}")
        scores[key] = score
    hallucination = parsed["hallucination"]
    if isinstance(hallucination, str):
        normalized = hallucination.strip().lower()
        if normalized not in {"true", "false"}:
            raise ValueError("Invalid hallucination value")
        hallucination = normalized == "true"
    if not isinstance(hallucination, bool):
        raise TypeError("Invalid hallucination type")
    return {**scores, "hallucination": hallucination, "reason": str(parsed.get("reason", ""))}


def judge(
    ollama_url: str,
    model: str,
    query: str,
    reference: str,
    candidate: str,
) -> dict[str, Any]:
    prompt = JUDGE_PROMPT.format(
        query=query,
        reference=reference,
        candidate=candidate,
    )
    response = post_json(
        ollama_url,
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "keep_alive": "30m",
            "options": {"temperature": 0, "seed": 314159, "num_predict": 256},
        },
    )
    if not isinstance(response, dict) or not isinstance(response.get("response"), str):
        raise TypeError("Invalid judge response")
    return parse_judge_json(response["response"])


def deterministic_scores(reference: str, candidate: str) -> dict[str, Any]:
    from rag.identifiers import extract_models

    expected = set(extract_models(reference))
    matched = expected.intersection(extract_models(candidate))
    return {
        "token_f1": token_f1(reference, candidate),
        "char_similarity": SequenceMatcher(None, reference, candidate).ratio(),
        "number_unit_recall": fact_recall(NUMBER_UNIT_RE, reference, candidate),
        "model_code_recall": len(matched) / len(expected) if expected else None,
        "url_recall": fact_recall(URL_RE, reference, candidate),
    }


def mean_present(rows: list[dict[str, Any]], key: str) -> float | None:
    values = [row[key] for row in rows if row.get(key) is not None]
    return statistics.mean(values) if values else None


def summarize(rows: list[dict[str, Any]], paired: list[dict[str, Any]]) -> dict[str, Any]:
    # Semantic comparisons need both judgments. Timing and text metrics do not.
    return {
        "count": len(rows),
        "semantic_pass_rate": mean_present(paired, "semantic_pass"),
        "average_correctness": mean_present(paired, "correctness"),
        "average_completeness": mean_present(paired, "completeness"),
        "average_relevance": mean_present(paired, "relevance"),
        "hallucination_rate": mean_present(paired, "hallucination"),
        "average_token_f1": statistics.mean(row["token_f1"] for row in rows),
        "average_char_similarity": statistics.mean(row["char_similarity"] for row in rows),
        "number_unit_recall": mean_present(rows, "number_unit_recall"),
        "model_code_recall": mean_present(rows, "model_code_recall"),
        "url_recall": mean_present(rows, "url_recall"),
        "average_generation_seconds": statistics.mean(row["generation_seconds"] for row in rows),
        "average_tokens_per_second": mean_present(rows, "tokens_per_second"),
    }


def clean_float(value: float | None) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(value, 6)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--ollama-api", default="http://127.0.0.1:11434/api/generate")
    parser.add_argument("--judge-model")
    args = parser.parse_args()

    if "holdout" in str(args.input.resolve()).lower():
        raise ValueError("Holdout files are forbidden in this development A/B score run.")
    if args.output.exists():
        raise FileExistsError(f"A/B summary already exists: {args.output}")

    load_dotenv(PROJECT_ROOT / ".env")
    judge_model = (
        args.judge_model or os.getenv("AB_JUDGE_MODEL") or os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
    )
    generations = [
        json.loads(line)
        for line in args.input.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not generations:
        raise ValueError("Generation file is empty")

    case_results: list[dict[str, Any]] = []
    parse_failures = 0
    for index, generation in enumerate(generations, start=1):
        case_result = {"name": generation["name"], "arms": {}}
        for arm in ("baseline", "rag"):
            answer = generation[arm]["answer"]
            deterministic = deterministic_scores(generation["reference"], answer)
            try:
                judged = judge(
                    args.ollama_api,
                    judge_model,
                    generation["query"],
                    generation["reference"],
                    answer,
                )
            except (ValueError, KeyError, TypeError):
                parse_failures += 1
                judged = {
                    "correctness": None,
                    "completeness": None,
                    "relevance": None,
                    "hallucination": None,
                    "reason": "judge_parse_failure",
                }
                semantic_pass = None
            else:
                semantic_pass = (
                    judged["correctness"] >= 4
                    and judged["completeness"] >= 4
                    and judged["relevance"] >= 4
                    and not judged["hallucination"]
                )
            arm_result = {
                **deterministic,
                **judged,
                "semantic_pass": semantic_pass,
                "generation_seconds": generation[arm]["wall_seconds"],
                "tokens_per_second": generation[arm].get("tokens_per_second"),
            }
            case_result["arms"][arm] = arm_result
        case_result["paired"] = all(
            arm["semantic_pass"] is not None for arm in case_result["arms"].values()
        )
        case_results.append(case_result)
        print(f"[{index}/{len(generations)}] {generation['name']} judged")

    paired = [case for case in case_results if case["paired"]]

    def arm_summary(arm):
        return summarize(
            [case["arms"][arm] for case in case_results],
            [case["arms"][arm] for case in paired],
        )

    baseline_summary = arm_summary("baseline")
    rag_summary = arm_summary("rag")
    delta = {
        key: rag_summary[key] - baseline_summary[key] if paired else None
        for key in (
            "semantic_pass_rate",
            "hallucination_rate",
            "average_correctness",
            "average_completeness",
        )
    }
    checks = {
        "semantic_pass_rate_improvement_ge_10pp": (
            None if parse_failures else delta["semantic_pass_rate"] >= 0.10
        ),
        "average_correctness_not_lower": None
        if parse_failures
        else delta["average_correctness"] >= 0,
        "hallucination_rate_not_higher": None
        if parse_failures
        else delta["hallucination_rate"] <= 0,
    }
    output = {
        "created_at": datetime.now(UTC).isoformat(),
        "status": "INCOMPLETE" if parse_failures else ("PASS" if all(checks.values()) else "FAIL"),
        "mode": "same_model_same_prompt_local_blind_judge",
        "judge_model": judge_model,
        "input": str(args.input.resolve()),
        "case_count": len(generations),
        "valid_pairs": len(paired),
        "judge_parse_failures": parse_failures,
        "baseline": baseline_summary,
        "rag": rag_summary,
        "delta": delta,
        "checks": checks,
        "case_results": case_results,
    }

    def normalize_floats(value: Any) -> Any:
        if isinstance(value, float):
            return clean_float(value)
        if isinstance(value, list):
            return [normalize_floats(item) for item in value]
        if isinstance(value, dict):
            return {key: normalize_floats(item) for key, item in value.items()}
        return value

    output = normalize_floats(output)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(output, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print("\nA/B summary")
    fields = ("status", "valid_pairs", "judge_parse_failures", "baseline", "rag", "delta", "checks")
    print(json.dumps({key: output[key] for key in fields}, ensure_ascii=False, indent=2))
    print(f"Output: {args.output}")
    return 0 if output["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
