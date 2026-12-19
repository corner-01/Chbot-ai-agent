"""Review the Git index for accidental data, binary files and common credentials."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
PRIVATE_DIRS = {
    ".cache",
    ".runtime",
    "data",
    "models",
    "knowledge_data",
    "local_skills",
    "logs",
    "uploads",
    "exports",
    "backups",
    "node_modules",
    "results",
    "holdout",
    "dist",
    "venv",
    ".venv",
}
TEXT = {
    ".py",
    ".ts",
    ".tsx",
    ".css",
    ".md",
    ".svg",
    ".html",
    ".yaml",
    ".yml",
    ".sh",
    ".ps1",
    ".example",
}
EXACT = {
    "LICENSE",
    "Dockerfile",
    ".gitignore",
    ".dockerignore",
    ".gitattributes",
    "web/package.json",
    "web/package-lock.json",
    "web/tsconfig.json",
    "web/.prettierrc.json",
    "services/vision/requirements.txt",
}
SCREENSHOTS = {f"docs/images/{name}.png" for name in ("desktop", "mobile", "skills")}
CREDENTIAL = re.compile(
    rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|"
    rb"(?:sk-|gh[pors]_|github_pat_|AKIA|xox[baprs]-)[a-zA-Z0-9_-]{16,}|"
    rb"(?i:https?|rediss?)://[^\s/@]+:[^\s/@]+@"
)
ASSIGNMENT = re.compile(rb"(?im)^\s*[\w]*(?:KEY|PASSWORD|TOKEN|SECRET)\s*=[ \t]*[^\s#]")
MAX_BYTES = 2 * 1024 * 1024


def check_path(name: str, mode: str) -> str:
    path = PurePosixPath(name)
    if mode not in {"100644", "100755"}:
        return "non-regular file"
    if PRIVATE_DIRS.intersection(p.casefold() for p in path.parts):
        return "private directory"
    if path.name.startswith(".env") and path.name != ".env.example":
        return "configuration"
    if name in EXACT | SCREENSHOTS or re.fullmatch(r"requirements(?:-[a-z]+)?\.txt", name):
        return ""
    if path.suffix.lower() not in TEXT or name.lower().endswith(".local.yaml"):
        return "unexpected file type"
    return ""


def check_blob(name: str, data: bytes) -> str:
    if name in SCREENSHOTS:
        return "" if data.startswith(b"\x89PNG\r\n\x1a\n") else "unexpected screenshot format"
    if b"\0" in data:
        return "unexpected binary"
    if CREDENTIAL.search(data) or (name.endswith(".env.example") and ASSIGNMENT.search(data)):
        return "possible credential"
    return ""


def git(*args, data=None):
    return subprocess.run(
        ["git", *args], cwd=ROOT, input=data, stdout=subprocess.PIPE, check=True
    ).stdout


def main() -> int:
    entries = git("ls-files", "--stage", "-z").rstrip(b"\0").split(b"\0")
    if not entries[0]:
        raise RuntimeError("No files in the Git index")
    pending, findings = [], []
    for entry in entries:
        meta, raw_name = entry.split(b"\t", 1)
        mode, oid, stage = meta.decode("ascii").split()
        name = raw_name.decode("utf-8")
        reason = "unmerged file" if stage != "0" else check_path(name, mode)
        if reason:
            findings.append((name, reason))
        else:
            pending.append((name, oid))

    # Inspect staged blobs, even if an unstaged edit has since removed a secret.
    ids = "".join(oid + "\n" for _, oid in pending).encode("ascii")
    sizes = git("cat-file", "--batch-check=%(objectsize)", data=ids).splitlines()
    approved = []
    for (name, oid), size in zip(pending, sizes, strict=True):
        if int(size) > MAX_BYTES:
            findings.append((name, "file exceeds review limit"))
        else:
            approved.append((name, oid))
    ids = "".join(oid + "\n" for _, oid in approved).encode("ascii")
    from io import BytesIO

    blobs = BytesIO(git("cat-file", "--batch", data=ids))
    for name, oid in approved:
        found, kind, size = blobs.readline().decode("ascii").split()
        if found != oid or kind != "blob":
            raise RuntimeError("Unexpected Git object")
        reason = check_blob(name, blobs.read(int(size)))
        if blobs.read(1) != b"\n":
            raise RuntimeError("Incomplete Git output")
        if reason:
            findings.append((name, reason))
    for name, reason in findings:
        print(f"{name!r}: {reason}")
    print(
        f"Checked {len(entries)} indexed files, {len(findings)} flagged. Review text and screenshots manually."
    )
    return int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())
