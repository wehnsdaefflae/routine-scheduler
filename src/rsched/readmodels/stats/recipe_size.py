"""How long each routine's recipe is now and was `TREND_DAYS` ago — the Stats tab's recipe bars
and their trend chip.

The recipe is the file set `recipe_versions` versions. Sizes are BYTES, served under the wire's
`chars` names. The baseline comes from git, so a dir without history, a repo younger than the
lookback or a git failure reads as None and the console hides the trend: nothing here fails the
Stats call.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core import memo
from rsched.git import libgit
from rsched.library.recipe_versions import RECIPE_PATHSPECS

#: The trend lookback: current length vs the recipe as committed this many days ago.
TREND_DAYS = 30


def _current_bytes(routine_dir: Path) -> int:
    """The recipe's live size. A dot-file is not recipe: `paths.atomic_write` stages every write
    as one beside its target, so counting it would count a revision in flight twice.
    """
    total = 0
    for spec in RECIPE_PATHSPECS:
        p = routine_dir / spec
        files = [p] if p.is_file() else list(p.rglob("*")) if p.is_dir() else []
        for f in files:
            if f.name.startswith("."):
                continue
            try:
                total += f.stat().st_size if f.is_file() else 0
            except OSError:                 # vanished between the listing and its stat
                continue
    return total


def _baseline_bytes(routine_dir: Path) -> int | None:
    """The recipe's size at the newest commit at least TREND_DAYS old, or None.

    Two git subprocesses, so it is cached on the repo's reflog, which every commit appends to.
    The date rides in the key because the lookback is relative to today.
    """
    return memo.memoized(f"recipe-baseline:{routine_dir}:{datetime.now(UTC).date().isoformat()}",
                         [routine_dir / ".git" / "logs" / "HEAD"],
                         lambda: _read_baseline_bytes(routine_dir))


def _read_baseline_bytes(routine_dir: Path) -> int | None:
    if not (routine_dir / ".git").is_dir():
        return None
    try:
        r = libgit.git(routine_dir, "rev-list", "-1",
                       f"--before={TREND_DAYS} days ago", "HEAD")
        commit = r.stdout.strip()
        if r.returncode != 0 or not commit:
            return None
        r = libgit.git(routine_dir, "ls-tree", "-r", "-l", commit, "--", *RECIPE_PATHSPECS)
        if r.returncode != 0:
            return None
    except (OSError, subprocess.TimeoutExpired):
        return None
    total = 0
    for line in r.stdout.splitlines():
        # "<mode> blob <hash> <size>\t<path>" — -l appends the blob size column
        meta = line.split("\t", 1)[0].split()
        if len(meta) == 4 and meta[1] == "blob" and meta[3].isdigit():
            total += int(meta[3])
    return total


def recipe_sizes(server: ServerConfig) -> dict:
    """{"trend_days": N, "by_routine": {slug: {"chars", "chars_baseline"}}} over every routine
    dir with a routine.yaml — an unloadable config or an empty recipe included, because an empty
    bar is a finding. Conversations have no recipe and are left out.
    """
    out: dict[str, dict] = {}
    home = server.routines_home
    if home.is_dir():
        for d in sorted(home.iterdir()):
            if d.name.startswith(".") or not (d / "routine.yaml").is_file():
                continue
            out[d.name] = {"chars": _current_bytes(d), "chars_baseline": _baseline_bytes(d)}
    return {"trend_days": TREND_DAYS, "by_routine": out}
