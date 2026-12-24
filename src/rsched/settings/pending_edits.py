"""The mid-run EDIT QUEUE — a web edit of a routine's own files made while a run is active,
held durably and replayed when the run ends.

A live run's autocommit races a web-side commit on the git index, so the web layer only RECORDS
the edit (`.control/pending-edits/<slug>/pe-*.json`, sorting in queue order) and the daemon
replays the queue at the reap that follows the finish, single-writer. A queued edit and an
immediate one land identically: each endpoint's idle path calls the applier its replay uses.
Only non-destructive edits queue, and appliers never touch the web layer.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from rsched.core import spool
from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write, read_json, resolve_rel
from rsched.git import libgit
from rsched.library import recipe_versions

FAMILY = "pending-edits"
PREFIX = "pe"
MAX_PENDING_EDITS = 64   # spool cap per routine — past it the web rejects with 429


# -- appliers: (routine_dir, payload, routines_home) -> result dict; raise on invalid ----
# `routines_home` is the instance whose health stream hears about a commit that did not land.

def apply_file(routine_dir: Path, payload: dict, routines_home: Path, *,
               queued: bool = True) -> dict:
    """Write one of the routine's own files and commit it. The endpoint calls this with
    `queued=False` on an idle routine and the reap replays it as queued; the commit message is
    the only difference. Atomic, so a scan or a starting run reads the old file or the new one.
    """
    rel = str(payload["path"])
    atomic_write(resolve_rel(routine_dir, rel), str(payload.get("content", "")))
    # Scoped to the edited file: an unscoped stage would ship whatever else is dirty in the
    # routine's tree under this message.
    libgit.commit(routine_dir, f"edit {rel} via web" + (" (queued mid-run)" if queued else ""),
                  routines_home=routines_home, paths=[rel], only=True)
    return {"path": rel}


def apply_recipe_revert(routine_dir: Path, payload: dict, routines_home: Path) -> dict:
    """Roll the recipe back to before a commit, through the `recipe_versions.revert_recipe` the
    endpoint itself uses (it commits under the lock).
    """
    return recipe_versions.revert_recipe(routine_dir, str(payload["commit"]),
                                 routines_home=routines_home)


#: Edit kind → its applier. The keys ARE the queueable kinds: a kind without an applier is
#: refused at queue time, and a stale spooled one is recorded as failed and dropped at replay.
APPLIERS: dict[str, Callable[[Path, dict, Path], dict]] = {
    "file": apply_file,
    "recipe_revert": apply_recipe_revert,
}


# -- the spool --------------------------------------------------------------------------

def spool_dir(routines_home: Path, slug: str) -> Path:
    """The directory holding the routine's queued edits."""
    return spool.spool_dir(routines_home, FAMILY, slug)


def pending(routines_home: Path, slug: str) -> list[Path]:
    """Unapplied edit files, oldest first (filename sorts chronologically)."""
    return spool.pending(routines_home, FAMILY, slug, PREFIX)


def pending_count(routines_home: Path, slug: str) -> int:
    """How many edits wait for the routine's run to end."""
    return len(pending(routines_home, slug))


def queue(routines_home: Path, slug: str, kind: str, payload: dict[str, Any]) -> Path:
    """Record one pending edit durably. Raises ValueError for a kind with no applier."""
    if kind not in APPLIERS:
        raise ValueError(f"not a queueable edit kind: {kind!r}")
    return spool.write(routines_home, FAMILY, slug,
                       {"kind": kind, "payload": payload, "ts": now_iso()}, prefix=PREFIX)


def apply_pending(routine_dir: Path, routines_home: Path, slug: str) -> list[dict]:
    """Replay every queued edit for `slug`, oldest first, dropping each file as it is applied,
    and return one result row per edit. Called after the run ends in ANY terminal state.

    An edit that raises is RECORDED in its row and its file dropped, so one bad edit cannot
    wedge the queue; the rest still apply.
    """
    results: list[dict] = []
    for path in pending(routines_home, slug):
        rec = read_json(path)
        if not isinstance(rec, dict):
            path.unlink(missing_ok=True)
            continue
        kind = str(rec.get("kind") or "")
        applier = APPLIERS.get(kind)
        row: dict = {"kind": kind, "ts": rec.get("ts")}
        try:
            if applier is None:
                raise ValueError(f"unknown edit kind {kind!r}")
            row["result"] = applier(routine_dir, dict(rec.get("payload") or {}),
                                    routines_home)
            row["ok"] = True
        except (KeyError, TypeError, ValueError, OSError, recipe_versions.RecipeError) as exc:
            row["ok"] = False
            row["error"] = f"{type(exc).__name__}: {exc}"
        results.append(row)
        path.unlink(missing_ok=True)
    return results
