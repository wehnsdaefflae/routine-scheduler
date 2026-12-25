"""Which `.memory/` notes a routine's runs actually READ — counted by the engine, per note.

The record is `.memory/.reads.json`, engine-owned like INDEX.md beside it and updated once per
depth-0 routine run at the close-out. Per note: the run it was first seen at, the last run that
read it, how many did, how many were POINTED at it by `recall`, and how many of those read it.
The counts decide nothing: the review leg names unread notes, but absence of a read is no proof
of no value, so nothing is deleted for it.
"""

from __future__ import annotations

import logging
from pathlib import Path

from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.loop.run_context import RunContext

from . import index

log = logging.getLogger(__name__)

#: The record's file name inside `.memory/` — not a `*.md`, so never a note.
SIDECAR = ".reads.json"

#: Counted runs without a read before a note is unread.
UNREAD_RUNS = 20


def mark_read(ctx: RunContext, mem_dir: Path, name: str) -> None:
    """This run read `name` from `mem_dir` — counted only from the routine's own notebook, since
    an open job lends a run its workspace's.
    """
    try:
        own = mem_dir.resolve() == (ctx.routine.dir / ".memory").resolve()
    except OSError:
        return
    if own:
        ctx.notes_read.add(name)


def mark_pointed(ctx: RunContext, name: str) -> None:
    """The recall layer pointed this run at `name`."""
    ctx.notes_pointed.add(name)


def _load(mem_dir: Path) -> dict:
    data = read_json(mem_dir / SIDECAR, {})
    if not isinstance(data, dict) or not isinstance(data.get("notes"), dict):
        return {"runs": 0, "notes": {}}
    return {"runs": int(data.get("runs") or 0), "notes": dict(data["notes"])}


def record(ctx: RunContext) -> None:
    """At the close-out: count this run, and the notes it read and was pointed at."""
    mem_dir = ctx.routine.dir / ".memory"
    if not mem_dir.is_dir():
        return
    try:
        data = _load(mem_dir)
        run = data["runs"] + 1
        notes: dict = {}
        for name in index.topics(mem_dir):
            row = data["notes"].get(name)
            row = dict(row) if isinstance(row, dict) else {"first_run": run, "reads": 0}
            was_read, was_pointed = name in ctx.notes_read, name in ctx.notes_pointed
            if was_read:
                row["last_read_run"] = run
            for key, counts in (("reads", was_read), ("pointed", was_pointed),
                                ("pointed_read", was_pointed and was_read)):
                if counts:
                    row[key] = int(row.get(key) or 0) + 1
            notes[name] = row
        atomic_write_json(mem_dir / SIDECAR, {"runs": run, "notes": notes})
    except (OSError, ValueError, TypeError) as exc:   # a count must never cost the close-out
        log.warning("notereads: could not record %s: %s", mem_dir, exc)


def unread(mem_dir: Path, *, runs: int = UNREAD_RUNS) -> list[str]:
    """The notes no run has read in the last `runs` counted runs, oldest-read first. A note never
    read ages from when it was first seen, so a new one is never unread.
    """
    data = _load(mem_dir)
    now = data["runs"]
    stale: list[tuple[int, str]] = []
    for name, row in data["notes"].items():
        if not isinstance(row, dict) or not (mem_dir / f"{name}.md").is_file():
            continue
        since = int(row.get("last_read_run") or row.get("first_run") or now)
        if now - since >= runs:
            stale.append((since, name))
    return [name for _, name in sorted(stale)]
