"""`run_corrected`: a run that ended not-ok, was resumed, and finished `ok` — the row that
says so, and how a reader resolves the run's earlier endings against it.

A resume reuses the run id, so the run's own records self-correct; the health stream is
append-only and cannot. A correction therefore SUPERSEDES and never erases: the original rows
stay as written and a LATER row names what it resolves. Readers compare stamps, never a flat
"this run was corrected" flag, so a leg that fails again after a correction is counted again.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from rsched.core import memo

from . import stream
from .log import log_health_event

#: The event this module files. Never cooled down (a suppressed correction leaves the original
#: ending standing on every surface) and never blocked work (a corrected run did its work).
EVENT = "run_corrected"

#: The endings a later `ok` finish of the same run contradicts outright.
CORRECTED_ENDINGS = ("run_failed", "run_canceled", "orphaned_run", "run_partial",
                     "budget_exhausted")

#: `wrong_turn_detected`'s one correctable reason: the turn that produced nothing and ended the
#: run. The other reasons measure turns that were paid for and wasted, which a resume does not
#: give back.
CORRECTED_TURN_REASON = "attempts_exhausted"


def is_correctable(rec: dict) -> bool:
    """Whether this row CLAIMS the run did not finish — the only kind a correction supersedes.

    A `budget_exhausted` whose own status is `ok` claims no such thing, and `finish_gate_failed`
    says the checks did not judge an ending, which a later checked ending does not undo.
    """
    event = rec.get("event")
    if event == "budget_exhausted":
        return str(rec.get("status") or "partial") != "ok"
    if event == "wrong_turn_detected":
        return rec.get("reason") == CORRECTED_TURN_REASON
    return event in CORRECTED_ENDINGS


def _label(rec: dict) -> str:
    """One ending as the correction's detail names it: the event, plus the field that says
    which flavour of it (`attempts_exhausted`, `turns`) where the row carries one.
    """
    event = str(rec.get("event") or "")
    qualifier = rec.get("reason") or rec.get("resource")
    return f"{event} ({qualifier})" if qualifier else event


def _pending(records: list[dict], run_id: str) -> tuple[list[str], list[str]]:
    """The endings of `run_id` no correction has superseded yet — (event names, labels), oldest
    first. Stops at the run's own last correction, so a second resume corrects only what
    happened after the first.
    """
    names: list[str] = []
    labels: list[str] = []
    for rec in reversed(records):
        if str(rec.get("run_id") or "") != run_id:
            continue
        if rec.get("event") == EVENT:
            break
        if not is_correctable(rec):
            continue
        name = str(rec.get("event") or "")
        if name not in names:
            names.insert(0, name)
        labels.insert(0, _label(rec))
    return names, labels


def record(routines_home: Path | str, *, routine: str, run_id: str, summary: str = "") -> None:
    """File one `run_corrected` row when this run has earlier endings to supersede — called at
    the finish of a run that ended `ok`, and silent for the ordinary run with nothing behind it.
    """
    try:
        if not run_id:
            return
        home = Path(routines_home)
        names, labels = _pending(stream.health_records(home), str(run_id))
        if not names:
            return
        detail = "resumed and finished ok, superseding " + ", ".join(labels)
        log_health_event(home, EVENT, routine=routine, run_id=str(run_id),
                         detail=f"{detail}. {summary}" if summary else detail,
                         superseded=names)
    except Exception:
        # Best-effort like every writer on this stream: a correction that raises must never
        # cost the finish it describes.
        return


def corrections(routines_home: Path) -> dict[str, datetime]:
    """Each corrected run id → the instant of its NEWEST correction. SHARED: do not mutate."""
    path = stream.stream_path(routines_home)

    def latest() -> dict[str, datetime]:
        out: dict[str, datetime] = {}
        for when, rec in stream.stamped(routines_home):
            run_id = str(rec.get("run_id") or "")
            if rec.get("event") == EVENT and run_id:
                out[run_id] = max(when, out.get(run_id, when))
        return out

    return memo.memoized_shared(f"health-corrections:{path}", [path], latest)


def _corrected_after(corrected: dict[str, datetime], run_id: str, when: datetime) -> bool:
    at = corrected.get(run_id)
    return at is not None and at >= when


def superseded(rec: dict, when: datetime, corrected: dict[str, datetime]) -> bool:
    """Whether a later `ok` finish of this row's run superseded it. `when` is the row's own
    stamp and `corrected` is `corrections()`.
    """
    return is_correctable(rec) and _corrected_after(corrected, str(rec.get("run_id") or ""), when)


def resolve(rec: dict, when: datetime, corrected: dict[str, datetime]) -> dict | None:
    """One row as a reader should see it once corrections are applied: None when it is
    `superseded`, an annotated COPY when the row stands but its not-ok verdict does not, else
    the record itself.

    The lane-chain close is the annotated case: its remaining members really did not run, so
    the row stays — what it stops claiming is that the member named in `stopped_by` failed.
    """
    if superseded(rec, when, corrected):
        return None
    stopped_by = str(rec.get("stopped_by") or "")
    if stopped_by and _corrected_after(corrected, stopped_by, when):
        return {**rec, "detail": str(rec.get("detail") or "") + _lane_note(stopped_by),
                "corrected": True}
    return rec


def _lane_note(stopped_by: str) -> str:
    """What a corrected member adds to a lane chain's not-ok close."""
    return (f" — {stopped_by} was resumed and finished ok, so this close's not-ok verdict is "
            "superseded; the chain's remaining members still did not run")
