"""OBLIGATIONS — what a person asked of a ROUTINE that no run has finished, carried until one does.

At the end of every depth-0 routine run the goals still OPEN are kept in `state/obligations.json`,
engine-owned so no run can close one by editing the file, and the next run's ledger starts with
them. An obligation ends when a run MEETS it, the person drops it in later words, or the operator
settles one that waits on him; the daemon names those open longer than `OVERDUE_DAYS`.

A conversation keeps its goals in its own transcript and needs none of this.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, read_json
from rsched.runs.runkind import is_conversation
from rsched.sandbox import sealednames

from . import goals

if TYPE_CHECKING:
    from rsched.engine.loop.run_context import RunContext

FILE = Path(sealednames.OBLIGATIONS_FILE)
#: How long an obligation may stay open before the daemon names it as owed work.
OVERDUE_DAYS = 7
#: How many settled rows the file keeps — enough to cover any run in flight, not a history.
SETTLED_KEEP = 50


def _rows(routine_dir: Path, key: str) -> list[dict]:
    """The well-formed rows filed under `key` (`open` or `settled`), oldest first."""
    data = read_json(routine_dir / FILE)
    rows = data.get(key) if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict) and r.get("id")] if isinstance(rows, list) \
        else []


def load(routine_dir: Path) -> list[dict]:
    """The open obligations on file, oldest first."""
    return _rows(routine_dir, "open")


def carried(routine_dir: Path) -> list[dict]:
    """The ledger entries a fresh run starts with: every open obligation, as an open goal whose
    grounding lies in an EARLIER run (`goals.CARRIED`).
    """
    return [{**goals.blank(str(r["id"]), str(r.get("text") or ""), str(r.get("quote") or ""),
                           source="carried", heard=goals.CARRIED, turn=0),
             "since": str(r.get("since") or ""), "remains": str(r.get("remains") or ""),
             "from_run": str(r.get("from_run") or ""), "waits": str(r.get("waits") or ""),
             "waits_was": str(r.get("waits") or ""),
             "waits_since": str(r.get("waits_since") or "")}
            for r in load(routine_dir)]


def save(ctx: RunContext) -> None:
    """Keep this run's still-open goals for the next one: a routine's own depth-0 run only. A
    goal met or dropped this run leaves the file, and one the operator settled while the run
    was in flight is not written back.
    """
    if ctx.depth > 0 or is_conversation(ctx):
        return
    today = now_iso()[:10]
    path = ctx.routine.dir / FILE
    settled = _rows(ctx.routine.dir, "settled")
    gone = {(r["id"], r.get("from_run")) for r in settled}
    rows = []
    for g in goals.open_goals(ctx.goals):
        row = {"id": g["id"], "text": g["text"], "quote": g["quote"],
               "since": g.get("since") or today, "remains": g.get("remains") or "",
               "from_run": g.get("from_run") or ctx.run_id}
        if (row["id"], row["from_run"]) in gone:
            continue
        if who := g.get("waits"):
            # the day it FIRST waited on this addressee, so a card is not re-dated each run
            kept = g.get("waits_since") if who == g.get("waits_was") else ""
            row.update(waits=who, waits_since=kept or today)
        rows.append(row)
    old = read_json(path)
    if isinstance(old, dict) and old.get("open") == rows and old.get("settled") == settled:
        return   # unchanged: a fresh stamp alone would be a diff in every run's commit
    if rows or settled or path.exists():
        atomic_write_json(path, {"updated": now_iso(), "open": rows, "settled": settled})


def settle(routine_dir: Path, ob_id: str, from_run: str, *, how: str, note: str = "") -> bool:
    """The operator's decision on an obligation that WAITED ON HIM: `how` is `met` or `dropped`.
    The row moves from `open` to `settled`, where `save` finds it. False when there is no such
    row.
    """
    path = routine_dir / FILE
    rows = load(routine_dir)
    hit = next((r for r in rows if r["id"] == ob_id and r.get("from_run") == from_run), None)
    if hit is None:
        return False
    settled = _rows(routine_dir, "settled")
    settled.append({"id": ob_id, "from_run": from_run, "text": hit.get("text", ""),
                    "how": how, "by": "operator", "at": now_iso(), "note": note})
    atomic_write_json(path, {"updated": now_iso(), "open": [r for r in rows if r is not hit],
                             "settled": settled[-SETTLED_KEEP:]})
    return True
