"""Isolate device-specific evidence before ranking and when recovering a parent record."""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass

from langchain_core.documents import Document

from rag.identifiers import extract_fault_codes, extract_models


def _subjects():
    return [
        re.compile(re.escape(t.strip()), re.I)
        for t in os.getenv("CHBOT_MEMORY_TOPICS", "").split(",")
        if t.strip()
    ]


def question_key(text: str) -> str:
    question = re.split(r"\n\s*(?:关键词|答案|answer)\s*[:：]", text, maxsplit=1, flags=re.I)[0]
    question = re.sub(r"^\s*(?:问题|question)\s*[:：]", "", question, flags=re.I)
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", question).casefold())


@dataclass(frozen=True)
class EvidenceScope:
    models: frozenset[str]
    codes: frozenset[str]
    subjects: tuple[re.Pattern, ...] = ()

    @classmethod
    def for_text(cls, text: str):
        return cls(
            frozenset(extract_models(text)),
            frozenset(extract_fault_codes(text)),
            tuple(p for p in _subjects() if p.search(text)),
        )

    def isolate(self, text: str) -> str:
        """Never combine the model from one device row with another row's alarm."""
        if any(not p.search(text) for p in self.subjects):
            return ""
        if not self.models and not self.codes:
            return text
        present = self.for_text(text)
        if not self.models <= present.models or not self.codes <= present.codes:
            return ""
        mixed = len(present.models) > 1 or (self.codes and len(present.codes) > 1)
        if not mixed:
            return text
        matched = []
        for line in re.split(r"\n+|(?<=[。；;])", text):
            scope = self.for_text(line)
            if (
                self.models <= scope.models
                and self.codes <= scope.codes
                and len(scope.models) <= 1
                and (not self.codes or len(scope.codes) <= 1)
            ):
                matched.append(line.strip())
        isolated = "\n".join(matched)
        return isolated if all(p.search(isolated) for p in self.subjects) else ""

    def parent_text(self, child: Document, parent: Document | None) -> str:
        if parent is None:
            return self.isolate(child.page_content)
        # A previously indexed row can now refer to different text after an import.
        if child.page_content not in parent.page_content:
            return ""
        scoped = self.isolate(parent.page_content)
        return scoped if self.compatible(child, scoped, parent) else ""

    @staticmethod
    def compatible(child: Document, scoped: str, parent: Document) -> bool:
        if not scoped or child.page_content not in parent.page_content:
            return False
        # When a mixed record was shortened, the retrieved child must overlap
        # the selected passage, not just another device elsewhere in the parent.
        return (
            scoped == parent.page_content
            or child.page_content in scoped
            or any(line and line in child.page_content for line in scoped.splitlines())
        )

    def window(self, text: str, child: Document, limit: int) -> str:
        """Bound context around the match. Only use identifiers present in the source."""
        if len(text) <= limit:
            return text
        offset = child.metadata.get("start_index")
        if not isinstance(offset, int) or not text.startswith(child.page_content, offset):
            offset = max(0, text.find(child.page_content))
        marker = " … "
        first = text.split("\n", 1)[0]
        header = first + marker if len(first) < limit // 2 and (self.models or self.codes) else ""
        size = limit - len(header)
        start = max(0, min(offset - size // 4, len(text) - size))
        if start < len(header):
            return text[:limit]
        return header + text[start : start + size]
