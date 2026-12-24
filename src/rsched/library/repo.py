"""The library repo as a whole: the directory each kind of document lives in, and its git HEAD.

A writer commits for itself through `libgit.commit` and a reader asks `libgit.git_log` for a
file's history; nothing here stands in front of either.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from rsched.git import libgit


def workflows_dir(home: Path) -> Path:
    return home / "workflows"


def rules_dir(home: Path) -> Path:
    return home / "rules"


def permissions_dir(home: Path) -> Path:
    return home / "permissions"


def head_commit(home: Path) -> str:
    """The library's short HEAD, as provenance: "" when git cannot say, whether it fails, is
    missing or runs out of time.
    """
    try:
        r = libgit.git(home, "rev-parse", "--short", "HEAD")
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""
