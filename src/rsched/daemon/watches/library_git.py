"""What the library watch reads from the library's git history. A missing repo or git binary is an
ordinary state for it — a fresh install has no library repo — so every read answers empty instead
of raising.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from rsched.git import libgit


def _read(repo: Path, *args: str) -> str:
    try:
        out = libgit.git(repo, *args)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


def head(repo: Path) -> str:
    """The commit HEAD names, or "" when there is none to read."""
    return _read(repo, "rev-parse", "HEAD")


def subject(repo: Path, rev: str) -> str:
    """The subject line of `rev`."""
    return _read(repo, "log", "-1", "--format=%s", rev)


def commits_touching(repo: Path, prev: str, rev: str, paths: list[str]) -> list[tuple[str, str]]:
    """The commits after `prev` up to `rev` that touched `paths`, newest first, as (sha, subject).
    Empty when the repo no longer holds `prev` (a restored bundle, a rewritten history).
    """
    if not (prev and paths):
        return []
    lines = _read(repo, "log", "--format=%H %s", f"{prev}..{rev}", "--", *paths).splitlines()
    return [(sha, said) for sha, _, said in (line.partition(" ") for line in lines) if sha]
