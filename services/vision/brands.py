"""Optional per-deployment product scope. Input comes from the operator, never the prompt."""

from __future__ import annotations

import os
import re
import unicodedata


def allowed_brands() -> tuple[str, ...]:
    return tuple(
        s.strip() for s in re.split("[,，]", os.getenv("VISION_ALLOWED_BRANDS", "")) if s.strip()
    )


def matches_brand(brand: str, text: str) -> bool:
    needle = unicodedata.normalize("NFKC", brand).casefold()
    value = unicodedata.normalize("NFKC", text).casefold()
    return re.search(r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])", value) is not None
