"""Metadata-only skill discovery, on-demand activation and process-local registration."""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path

from app.settings import vision_enabled
from app.skill_policy import TOOLS, SkillError, SkillPolicy, fingerprint, read_mapping

BUILTINS = Path(__file__).resolve().parents[1] / "skills"
MAX_HEADER = 8192
MAX_BODY = 65536
MAX_RESOURCE = 16384
_FIELDS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
_REF = re.compile(r"\]\((references/[^)\s]+)\)")


def valid_name(name: str) -> bool:
    return (
        1 <= len(name) <= 64
        and not name.startswith("-")
        and not name.endswith("-")
        and "--" not in name
        and name == name.lower()
        and all(c.isalnum() or c == "-" for c in name)
    )


@dataclass(frozen=True)
class SkillSpec:
    name: str
    title: str
    description: str
    handler: str
    triggers: tuple[str, ...]
    allowed: frozenset[str] | None
    asset: str
    path: Path
    version: tuple[int, ...]
    offset: int


@dataclass(frozen=True)
class Skill:
    spec: SkillSpec
    instructions: str
    public_text: str
    resources: tuple[tuple[Path, tuple[int, ...]], ...]


def _discover(path: Path, version: tuple[int, ...]) -> SkillSpec:
    name = path.parent.name
    if not valid_name(name):
        raise SkillError()
    with path.open("rb") as handle:
        if handle.readline(8).decode("utf-8-sig").strip() != "---":
            raise SkillError()
        header = bytearray()
        while True:
            line = handle.readline(MAX_HEADER + 1)
            if not line or len(header) + len(line) > MAX_HEADER:
                raise SkillError()
            if line.strip() == b"---":
                break
            header.extend(line)
        offset = handle.tell()
    data = read_mapping(header)
    if set(data) - _FIELDS or data.get("name") != name:
        raise SkillError()
    for field, limit in (
        ("description", 1024),
        ("compatibility", 500),
        ("license", 1024),
        ("allowed-tools", 1024),
    ):
        if field != "description" and field not in data:
            continue
        val = data.get(field)
        if not isinstance(val, str) or not 1 <= len(val.strip()) <= limit:
            raise SkillError()
    meta = data.get("metadata", {})
    if not isinstance(meta, dict) or any(
        not isinstance(x, str) for pair in meta.items() for x in pair
    ):
        raise SkillError()
    handler = meta.get("chbot-handler", "knowledge")
    if handler not in TOOLS:
        raise SkillError()
    triggers = tuple(
        t.strip().casefold()
        for t in re.split(r"[,，]", meta.get("chbot-triggers", ""))
        if t.strip()
    )
    allowed = frozenset(data["allowed-tools"].split()) if "allowed-tools" in data else None
    asset = meta.get("chbot-asset", "")
    if (handler == "guide") != bool(asset):
        raise SkillError()
    return SkillSpec(
        name,
        meta.get("chbot-title", name),
        data["description"].strip(),
        handler,
        triggers,
        allowed,
        asset,
        path,
        version,
        offset,
    )


def _text(path: Path, limit: int, offset: int = 0) -> str:
    with path.open("rb") as handle:
        handle.seek(offset)
        raw = handle.read(limit + 1)
    if len(raw) > limit or b"\0" in raw:
        raise SkillError()
    text = raw.decode("utf-8-sig").strip()
    if not text:
        raise SkillError()
    return text


def _resource(folder: Path, relative: str, kind: str) -> tuple[Path, tuple[int, ...]]:
    if not re.fullmatch(kind + r"/[\w.-]+\.(?:md|txt)", relative) or ".." in relative:
        raise SkillError()
    path = folder / relative
    fingerprint(path.parent, directory=True)
    return path, fingerprint(path)


def _load(spec: SkillSpec) -> Skill:
    if fingerprint(spec.path) != spec.version:
        raise SkillError()
    instructions = _text(spec.path, MAX_BODY, spec.offset)
    refs = list(dict.fromkeys(_REF.findall(instructions)))
    if len(refs) > 4:
        raise SkillError()
    resources = []
    for ref in refs:
        path, version = _resource(spec.path.parent, ref, "references")
        instructions += "\n\n" + _text(path, MAX_RESOURCE)
        resources.append((path, version))
    public = ""
    if spec.asset:
        path, version = _resource(spec.path.parent, spec.asset, "assets")
        public = _text(path, MAX_RESOURCE)
        resources.append((path, version))
    if fingerprint(spec.path) != spec.version:
        raise SkillError()
    return Skill(spec, instructions, public, tuple(resources))


class SkillRegistry:
    """Shared by all sessions. Only trusted local directories can supply a skill."""

    def __init__(self, extensions: Path | None = None):
        extra = extensions or Path(
            os.getenv("CHBOT_SKILLS_DIR") or BUILTINS.parent / "local_skills"
        )
        self.roots = tuple(dict.fromkeys((BUILTINS, extra.absolute())))
        self._lock = threading.RLock()
        self._catalog: dict[str, SkillSpec] = {}
        self._cache: dict[str, Skill] = {}
        self._disabled: set[str] = set()
        self.errors: dict[str, str] = {}
        self.refresh()

    def refresh(self, *, force: bool = False):
        with self._lock:
            catalog = {}
            errors = {}
            for root in self.roots:
                try:
                    fingerprint(root, directory=True)
                    folders = sorted(root.iterdir())
                except FileNotFoundError:
                    continue
                except (OSError, SkillError):
                    errors[root.name] = "UNREADABLE_ROOT"
                    continue
                for folder in folders:
                    name = folder.name
                    if name.startswith("."):
                        continue
                    path = folder / "SKILL.md"
                    try:
                        if not folder.is_dir():
                            continue
                        fingerprint(folder, directory=True)
                        version = fingerprint(path)
                        if name in catalog:
                            errors[name] = "DUPLICATE_NAME"
                            continue
                        prev = self._catalog.get(name)
                        if not force and prev and prev.path == path and prev.version == version:
                            catalog[name] = prev
                        else:
                            catalog[name] = _discover(path, version)
                    except FileNotFoundError:
                        continue
                    except (OSError, UnicodeError, SkillError):
                        errors[name] = "INVALID_MANIFEST"
            self._cache = {k: v for k, v in self._cache.items() if catalog.get(k) is v.spec}
            self._catalog = catalog
            self.errors = errors

    def list(self, *, public: bool = False) -> list[dict]:
        with self._lock:
            self.refresh()
            policy = SkillPolicy.current()
            items = []
            for spec in self._catalog.values():
                try:
                    self._authorize(spec.name, policy)
                    enabled = True
                except SkillError:
                    enabled = False
                item = {
                    "name": spec.name,
                    "description": spec.description,
                    "title": spec.title,
                    "handler": spec.handler,
                }
                if public:
                    if not enabled or (spec.handler == "image" and not vision_enabled()):
                        continue
                else:
                    item.update(enabled=enabled, loaded=spec.name in self._cache)
                items.append(item)
            return items

    @staticmethod
    def knowledge_route(query: str) -> str:
        return "knowledge-qa"

    def guard_retrieval(self, query: str) -> None:
        policy = SkillPolicy.current()
        policy.check_input(query)
        route = self.knowledge_route(query)
        self.check(route)

    def match(self, query: str) -> str | None:
        """Prefer the longest literal trigger. Never evaluate expressions from a manifest."""
        normalized = query.casefold()
        with self._lock:
            self.refresh()
            candidates = [
                (-len(t), spec.name)
                for spec in self._catalog.values()
                if spec.handler in {"knowledge", "guide"}
                for t in spec.triggers
                if t in normalized
            ]
            return min(candidates)[1] if candidates else None

    def _authorize(self, name: str, policy: SkillPolicy) -> SkillSpec:
        policy.check_name(name)
        spec = self._catalog.get(name)
        if not spec or name in self._disabled:
            raise SkillError()
        policy.check(name, spec.handler, spec.allowed)
        return spec

    def check(self, name: str) -> SkillSpec:
        with self._lock:
            self.refresh()
            return self._authorize(name, SkillPolicy.current())

    def register(self, name: str) -> None:
        with self._lock:
            self.refresh(force=True)
            spec = self._catalog.get(name)
            if not spec:
                raise SkillError()
            SkillPolicy.current().check(name, spec.handler, spec.allowed)
            self._disabled.discard(name)

    def unregister(self, name: str) -> None:
        with self._lock:
            self.refresh()
            if name not in self._catalog:
                raise SkillError()
            self._disabled.add(name)
            self._cache.pop(name, None)

    def activate(self, name: str) -> Skill:
        with self._lock:
            spec = self.check(name)
            try:
                cached = self._cache.get(name)
                if cached and all(
                    _resource(
                        spec.path.parent, f"{path.parent.name}/{path.name}", path.parent.name
                    )[1]
                    == version
                    for path, version in cached.resources
                ):
                    return cached
                self._cache[name] = skill = _load(spec)
                return skill
            except (OSError, UnicodeError, SkillError) as exc:
                self._cache.pop(name, None)
                raise SkillError() from exc
