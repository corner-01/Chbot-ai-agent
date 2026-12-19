"""Temporary test-only corpus. Never imported by the service."""

import json
import os
from unittest.mock import patch


def corpus(test, root):
    folder = root / "corpus"
    folder.mkdir()
    (folder / "rows.json").write_text(
        json.dumps(
            [
                dict(
                    instruction="ITEM-A1 E.20",
                    output="ITEM-A1 E.20 alarm test",
                    chapter="Test",
                    page=1,
                )
            ]
        ),
        encoding="utf-8",
    )
    test.enterContext(patch.dict(os.environ, {"CHBOT_LOCAL_KNOWLEDGE": str(folder)}))
