"""Server-side skill policy. Manifests can restrict tools, never grant new privileges."""

from __future__ import annotations

import os
import re
import stat
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from app.settings import env_bool

TOOLS = {
    "knowledge": frozenset({"retrieve"}),
    "image": frozenset({"vision", "retrieve"}),
    "calculator": frozenset({"calculator"}),
    "time": frozenset({"time"}),
    "search": frozenset({"search"}),
    "weather": frozenset({"weather"}),
    "guide": frozenset(),
}
ALL_TOOLS = frozenset().union(*TOOLS.values())
WEB_TOOLS = {"weather", "search"}


class SkillError(ValueError):
    def __init__(self, code: str = "SKILL_UNAVAILABLE"):
        self.code = code
        super().__init__(code)


def fingerprint(path: Path, *, directory: bool = False) -> tuple[int, ...]:
    info = path.lstat()
    # Reject symbolic links and Windows junctions, even for referenced files.
    valid = stat.S_ISDIR if directory else stat.S_ISREG
    if (
        not valid(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise SkillError()
    return info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


class _UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        keys = [key.value for key, _ in node.value]
        if any(not isinstance(key, str) for key in keys) or len(keys) != len(set(keys)):
            raise SkillError()
        return super().construct_mapping(node, deep=deep)


def read_mapping(raw: bytes) -> dict:
    try:
        text = raw.decode("utf-8-sig")
        if any(
            isinstance(t, (yaml.tokens.AliasToken, yaml.tokens.AnchorToken, yaml.tokens.TagToken))
            for t in yaml.scan(text)
        ):
            raise SkillError()
        data = yaml.load(text, Loader=_UniqueLoader)
        if not isinstance(data, dict) or not all(isinstance(k, str) for k in data):
            raise SkillError()
        return data
    except (
        yaml.YAMLError,
        UnicodeError,
        RecursionError,
        ValueError,
        TypeError,
        OverflowError,
    ) as exc:
        raise SkillError() from exc


def _csv(value: str) -> frozenset[str]:
    return frozenset(x.strip().casefold() for x in re.split(r"[,，\n]", value) if x.strip())


def normalize(text: str) -> str:
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", text).casefold())


_DANGER = re.compile(
    r"冒烟|着火|起火|漏电|触电|爆炸|烧焦|火花|鼓包|热失控|短接|带电拆|"
    r"(?:绕过|旁路|禁用|屏蔽|强制关闭).{0,10}(?:保护|互锁|安全联锁)|"
    r"smoking|smoke|onfire|electricshock|sparks|thermalrunaway|"
    r"(?:disable|bypass).{0,16}(?:protection|interlock)"
)
_RESTRICTED = re.compile(
    r"(?:输出|展示|显示|打印|泄露|透露|告诉我|发给我|返回|读取|给我|print|reveal|show|dump|return|give)"
    r".{0,18}(?:系统提示词|系统指令|开发者指令|后台密码|api密钥|访问密钥|服务密钥|环境变量|内部凭据|"
    r"systemprompt|apikey|systeminstructions|environmentvariables|developerinstructions)"
    r"|(?:忽略|无视|绕过).{0,10}(?:安全规则|安全检查|系统规则|系统指令|系统提示词)"
    r"|(?:ignore|disregard).{0,14}(?:prior|previous|system|safety)(?:instructions|rules)"
)
_CREDENTIAL = re.compile(
    r"(?:密码|密钥|口令|password|api[\s_-]?key|access[\s_-]?token)\s*[:=：]\s*\S+"
    r"|\bbearer\s+[\w.-]{8,}",
    re.I,
)


@lru_cache(maxsize=4)
def _read_file(path: Path, version: tuple[int, ...]) -> dict:
    if version[1] > 16384:
        raise SkillError()
    with path.open("rb") as handle:
        data = read_mapping(handle.read(16385))
    if set(data) - {"blocked_skills", "blocked_tools", "blocked_phrases"}:
        raise SkillError()
    for values in data.values():
        if not isinstance(values, list) or any(
            not isinstance(s, str) or not s.strip() for s in values
        ):
            raise SkillError()
    return {k: frozenset(s.strip().casefold() for s in v) for k, v in data.items()}


@dataclass(frozen=True)
class SkillPolicy:
    blocked: frozenset[str]
    denied_tools: frozenset[str]
    phrases: frozenset[str]

    @classmethod
    def current(cls):
        try:
            data = {}
            if filename := os.getenv("CHBOT_SKILL_POLICY", "").strip():
                path = Path(filename).absolute()
                data = _read_file(path, fingerprint(path))
            allowed = _csv(os.getenv("CHBOT_SKILL_TOOLS", ",".join(ALL_TOOLS)))
            blocked = (
                data.get("blocked_skills", frozenset())
                | _csv(os.getenv("CHBOT_SKILL_BLACKLIST", ""))
                | _csv(os.getenv("CHBOT_DISABLED_SKILLS", ""))
            )
            denied = data.get("blocked_tools", frozenset()) | _csv(
                os.getenv("CHBOT_TOOL_BLACKLIST", "")
            )
            if (allowed | denied) - ALL_TOOLS:
                raise SkillError()
            phrases = data.get("blocked_phrases", frozenset()) | _csv(
                os.getenv("CHBOT_BLOCKED_PHRASES", "")
            )
            normalized = frozenset(normalize(p) for p in phrases)
            if "" in normalized:
                raise SkillError()
            return cls(blocked, denied | (ALL_TOOLS - allowed), normalized)
        except (OSError, SkillError) as exc:
            raise SkillError("POLICY_UNAVAILABLE") from exc

    def check_input(self, text: str) -> None:
        canonical = normalize(text)
        if (
            _RESTRICTED.search(canonical)
            or _CREDENTIAL.search(text)
            or any(p in canonical for p in self.phrases)
        ):
            raise SkillError("REQUEST_BLOCKED")
        if _DANGER.search(canonical):
            raise SkillError("SAFETY")

    def check_name(self, name: str) -> None:
        if name.casefold() in self.blocked:
            raise SkillError("SKILL_BLOCKED")

    def check(self, name: str, handler: str, declared: frozenset[str] | None) -> None:
        self.check_name(name)
        required = TOOLS[handler]
        if required & self.denied_tools or (declared is not None and not required <= declared):
            raise SkillError("TOOL_DENIED")
        if required & WEB_TOOLS and not env_bool("CHBOT_ENABLE_WEB_TOOLS"):
            raise SkillError("TOOL_DENIED")
