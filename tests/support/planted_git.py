"""A repository as a run may leave it: history to work on, and a command planted for git to start."""

from __future__ import annotations

import subprocess
from pathlib import Path

from run_builders import git_in


def two_commit_repo(path: Path) -> Path:
    """Two commits, so an operation can go back to the first."""
    path.mkdir(parents=True)
    git_in(path, "init", "-q", "-b", "main")
    (path / "stages").mkdir()
    for text in ("1", "2"):
        (path / "a.txt").write_text(f"{text}\n", encoding="utf-8")
        (path / "stages" / "one.md").write_text(f"{text}\n", encoding="utf-8")
        git_in(path, "add", "-A")
        git_in(path, "commit", "-qm", text)
    return path


def planted_command(tmp_path: Path, repo: Path, *, filters: bool = True) -> tuple[Path, Path]:
    """A command that leaves a marker, and that marker. It passes its input through as a filter
    must, or ends at once: a transport that reads would wait for the far end."""
    marker, cmd = tmp_path / f"{repo.name}-ran", tmp_path / f"{repo.name}-cmd"
    cmd.write_text(f"#!/bin/sh\necho ran >> {marker}\n"
                   f"{'cat 2>/dev/null' if filters else ''}\nexit 0\n", encoding="utf-8")
    cmd.chmod(0o755)
    return cmd, marker


def bare_origin(tmp_path: Path, name: str) -> Path:
    """An empty bare repository to push to."""
    bare = tmp_path / f"{name}.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    return bare
