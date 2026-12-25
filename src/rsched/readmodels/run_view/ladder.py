"""One run's ESCALATION LADDER as the rail's strip shows it: which rung is current, how many
turns until the next, and what the last one ruled.

A fold of the oversight events the engine records in the run's own transcript
(`engine/oversight/ladder.py` is their only writer). A declined rung, a silent one and a broken
one stay apart: a supervisor that never ran must not read as a healthy run.
"""

from __future__ import annotations

from pathlib import Path
from typing import NamedTuple

from rsched.core import memo
from rsched.runs.transcript import read_events


class _Folded(NamedTuple):
    """What the transcript alone determines: the state, and the countdown's two inputs."""

    state: dict
    dispatch_turn: int
    next_rung_in: int


def ladder_state(run_dir: Path, *, turn: int = 0) -> dict | None:
    """The strip's facts for this run; None when no rung ever fired, was skipped or broke, which
    is what lets the rail hide the card. `last` is how the newest rung event ended (dispatched,
    ruled, silent, skipped or failed), and `last_reason` says why for the last three.

    `turn` is the live run's current turn; 0 leaves `turns_to_next` None, because a finished run
    has no next escalation. It stays out of the memo key: the rail polls every turn, and an entry
    per turn would evict the reusable ones.
    """
    fold = memo.memoized(f"ladder:{run_dir}", memo.transcript_paths(run_dir),
                         lambda: _fold(run_dir / "transcript.jsonl"))
    if fold is None:
        return None
    # Counted from the dispatch, as the engine counts it, so strip and trigger cannot disagree.
    if turn and fold.next_rung_in and fold.dispatch_turn:
        fold.state["turns_to_next"] = max(0, fold.dispatch_turn + fold.next_rung_in - turn)
    return fold.state


def _fold(transcript: Path) -> _Folded | None:
    """The transcript's oversight events folded in order; None when it holds none."""
    events, _ = read_events(transcript)
    state: dict = {"rung": 0, "dispatched": 0, "skipped": 0, "failed": 0, "verdict": "",
                   "disposition": "", "next_look": "", "turns_to_next": None, "last": "",
                   "last_reason": ""}
    dispatch_turn = next_rung_in = 0
    for ev in events:
        p = ev.get("payload") or {}
        match ev.get("type"):
            case "oversight_dispatch":
                state["dispatched"] += 1
                state["last"] = "dispatched"
                dispatch_turn = _int(p.get("turn"))
            case "oversight_directive":
                state["verdict"] = str(p.get("verdict") or "")
                state["disposition"] = str(p.get("disposition") or "")
                state["next_look"] = str(p.get("next_look") or "")
                state["last"] = "ruled"
                next_rung_in = _int(p.get("next_rung_in"))
            case "oversight_no_directive":
                state["last"] = "silent"
                state["last_reason"] = str(p.get("status") or "")
            case "oversight_skipped":
                state["skipped"] += 1
                state["last"] = "skipped"
                state["last_reason"] = str(p.get("reason") or "")
            case "oversight_failed":
                state["failed"] += 1
                state["last"] = "failed"
                state["last_reason"] = str(p.get("error") or "")
            case _:
                continue
        state["rung"] = max(state["rung"], _int(p.get("rung")))
    return _Folded(state, dispatch_turn, next_rung_in) if state["last"] else None


def _int(value: object) -> int:
    """A payload field as an int, 0 for anything else: a transcript is data on disk, and a record
    may carry anything or nothing.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return 0
    try:
        return int(value)
    except (ValueError, OverflowError):
        return 0
