"""Review negative feedback locally and export only human-authored regression cases."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import ValidationError

from app.feedback_store import FeedbackStore


def export_cases(store: FeedbackStore, path: Path) -> int:
    cases = store.reviewed_cases()
    if not cases:
        raise ValueError("No reviewed cases to export")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(
        path, "x", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)
    ) as output:
        json.dump({"cases": cases}, output, ensure_ascii=False, indent=2)
        output.write("\n")
    return len(cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    review = actions.add_parser("approve", help="Save a reviewed and de-identified correction")
    review.add_argument("request_id")
    review.add_argument(
        "--case",
        type=Path,
        required=True,
        help="JSON object with query, reference, expected_source and optional expected_row",
    )
    actions.add_parser("dismiss", help="Exclude a rating from regression cases").add_argument(
        "request_id"
    )
    actions.add_parser("export", help="Write new A/B input without raw feedback").add_argument(
        "--out", type=Path, required=True
    )
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    store = FeedbackStore()
    if not store.path.is_file():
        parser.error("Feedback database not found")
    try:
        if args.action == "export":
            print("Reviewed cases:", export_cases(store, args.out))
        else:
            case = None
            if args.action == "approve":
                case = json.loads(args.case.read_text(encoding="utf-8-sig"))
                if not isinstance(case, dict):
                    raise ValueError("Provide one JSON object")
            store.review(args.request_id, case)
            print("Review recorded")
    except ValidationError as exc:
        parser.error(str(exc.errors(include_input=False, include_url=False)))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
