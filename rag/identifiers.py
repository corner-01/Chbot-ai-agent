"""Canonical device identifiers shared by retrieval, vision and memory."""

import re
import unicodedata

_DASHES = str.maketrans("‐‑‒–—−", "------")
_MODEL = re.compile(
    r"(?<![a-z0-9])(?P<unknown>[a-z]{2,16}[ \t]*[-_][ \t]*(?=[a-z0-9._~-]*\d)[a-z0-9][a-z0-9~._-]*)",
    re.I,
)
_FAULT = re.compile(
    r"(?<![a-z0-9_-])(?:([a-z])[ \t]*\.[ \t]*(\d{1,4})|([efw])[ \t]*-?[ \t]*(\d{2,4}))(?![a-z0-9])",
    re.IGNORECASE,
)


def _normalized(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").translate(_DASHES)
    return re.sub(r"https?://[^\s，。]+", " ", text, flags=re.I)


def extract_models(text: str) -> tuple[str, ...]:
    models = {}
    for match in _MODEL.finditer(_normalized(text)):
        value = re.sub(r"\s*[-_]\s*", "-", match["unknown"], count=1)
        models[value.upper().rstrip("-_./")] = None
    return tuple(models)


def extract_model(text: str) -> str:
    return next(iter(extract_models(text)), "")


def extract_fault_codes(text: str) -> set[str]:
    """Normalize E021 / E-021 / E.021 without losing significant leading zeros."""
    return {
        f"{(a or b).upper()}.{digits or compact}"
        for a, digits, b, compact in _FAULT.findall(_normalized(text))
    }
