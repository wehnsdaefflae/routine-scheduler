"""The outcome label for a rule assist's HOLD: `remind_feedback`, routed by the shape of its id.

One side field carries both layers' labels, so the id says whose it is: a reminder id cannot
contain `/` (`reminders.ID_RE`) and an assist key always does (`Assist.key`). As in the reminder
layer, a label answers one hold, once — a label with no hold behind it is evidence about nothing —
and the tally is written by `assist_stats` alone.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rsched.engine.reminders.fields import feedback_entries
from rsched.reminders import assist_stats
from rsched.reminders.store import LABELS

#: The hold kinds whose label routes here: a rule assist's, and outside content's provenance hold,
#: whose `<rule>/<id>`-shaped key (`engine/reminders/provenance.KEY`) is tallied beside the assists'.
LABELLED_HOLDS = ("assist_hold", "provenance_hold")


def is_assist_key(rid: object) -> bool:
    """Is this id an ASSIST key rather than a reminder id?"""
    return isinstance(rid, str) and "/" in rid


def owed_from(events: list[dict]) -> dict[str, int]:
    """Holds not yet labelled per key, folded from the events inside the guard scope: a hold IS
    its observation and a label rides its action, so a label for a hold from before a restart
    still lands.
    """
    owed: dict[str, int] = {}
    for ev in events:
        payload = ev.get("payload") or {}
        if ev.get("type") == "assistant_action":
            for entry in feedback_entries(payload.get("remind_feedback")):
                rid = str(entry.get("id") or "") if isinstance(entry, dict) else ""
                if owed.get(rid, 0) >= 1:
                    owed[rid] -= 1
        elif ev.get("type") == "observation" and payload.get("kind") in LABELLED_HOLDS:
            # a rule hold names the assists it spent; a provenance hold its one `key`
            keys = payload.get("assists") or ([payload["key"]] if payload.get("key") else [])
            for key in keys:
                owed[str(key)] = owed.get(str(key), 0) + 1
    return {key: n for key, n in owed.items() if n > 0}


def apply(loop, fb: dict, reminder_path: Callable[[Any, dict], str]) -> str:
    """Record one label against a hold of this assist, in this run, not labelled yet; the note
    the run reads back. An id of the OTHER shape is handed to `reminder_path` unchanged.
    """
    rid = str(fb.get("id") or "")
    if not is_assist_key(rid):
        return reminder_path(loop, fb)
    label = str(fb.get("label") or "")
    owed = loop.assists.owed
    if label not in LABELS:
        return (f"{label!r} is not one of {list(LABELS)}, so nothing was recorded for {rid} — "
                "the labels are in the hold you are answering")
    if owed.get(rid, 0) < 1:
        return (f"no hold of {rid} in this run is waiting for a label, so the {label!r} label "
                "was not recorded — a label answers one hold, once")
    owed[rid] -= 1
    stats = assist_stats.record(loop.ctx.routine.dir, rid, label)
    return f"{rid} labelled {label} ({assist_stats.summary(stats)})"
