"""Mirroring into the hook stream what a RUN did: a reminder written, removed or disposed of,
and a message injected mid-run.

The stream's rows are `rsched/hooks/mirror.py`'s; this gives them the run's context. Every
function is best-effort, returns nothing, and is called AFTER the real work it records: a mirror
must never fail the write or the delivery itself. A later row about the same id is the later
fact, so "who muted this, and when" stays answerable.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rsched.hooks import mirror
from rsched.hooks.model import DEFAULT_DISPOSITION

if TYPE_CHECKING:
    from rsched.engine.loop.loop import EngineLoop
    from rsched.reminders.store import Reminder

#: What a mirror write swallows: a disk that refuses, or a record it cannot shape.
_BEST_EFFORT = (AttributeError, OSError, TypeError, ValueError)


def _record(loop: EngineLoop, record: dict, *, target: str = "", disposition: str = "") -> None:
    """One row about one reminder. An empty `target` addresses `self`: the routine's own slug
    would make the row indistinguishable from one a sibling set on it.
    """
    ctx = loop.ctx
    try:
        mirror.record_reminder(ctx.server.routines_home, record=record,
                               routine=ctx.routine.slug, run_id=ctx.run_id, target=target,
                               disposition=disposition)
    except _BEST_EFFORT:
        return


def reminder_written(loop: EngineLoop, reminder: Reminder, target: str = "") -> None:
    """A reminder added or revised — this routine's own, or set on the routine `target`. A write
    is not a disposal: a revised hook may still carry an expired `mute`, which this run did not
    decide.
    """
    _record(loop, reminder.as_record(), target=target, disposition=DEFAULT_DISPOSITION)


def reminder_removed(loop: EngineLoop, reminder: Reminder) -> None:
    """A routine DELETED ITS OWN reminder. Without this row a fold of the stream would re-raise
    it, and a reminder decides whether an action is held.
    """
    _record(loop, reminder.as_record(), disposition="remove")


def reminder_disposed(loop: EngineLoop, reminder: Reminder, disposition: str) -> None:
    """The HOLDER's say over a foreign hook: `keep`, `mute` or `remove`."""
    _record(loop, reminder.as_record(), target=loop.ctx.routine.slug, disposition=disposition)


def reminder_curated(loop: EngineLoop, record: dict, holder: str, disposition: str) -> None:
    """The CURATOR's disposal of a row in another routine's store: `dead` (retired, its tally
    kept) or `remove`. Addressed to the HOLDER, so a fold by addressee finds it beside the hook.
    """
    _record(loop, record, target=holder, disposition=disposition)


def injection_delivered(loop: EngineLoop, m: dict) -> None:
    """A mid-run message, once it is in the conversation: the row records a delivery, never an
    intent. Every channel comes here; `via` says which.
    """
    ctx = loop.ctx
    try:
        mirror.record_injection(
            ctx.server.routines_home, run_id=ctx.run_id, turn=ctx.turn,
            via=str(m.get("via") or ""), text=str(m.get("text") or ""),
            routine=ctx.routine.slug)
    except _BEST_EFFORT:
        return
