"""A question WITHDRAWN by the routine that asked it: the two dispositions and their stamp.

    retracted      {"ts", "reason"}                  the premise is gone; nothing replaces it
    superseded_by  {"ts", "by": "<qid>", "reason"}   that card is the live one now

The two shapes the report ledger folds onto a row, so a withdrawn card renders like a dropped
or folded report. A withdrawal is NOT an answer: no answer file is written and nothing reaches
a run — the record moves into the archive with its stamp (`questions.archive_withdrawn`).
"""

from __future__ import annotations

from rsched.core.ids import now_iso

#: The record key both dispositions set, for a reader that only needs to know THAT the card
#: left the open set.
WITHDRAWN = "withdrawn"

#: Retraction: the asking routine withdrew the card and nothing takes its place.
RETRACTED = "retracted"

#: Supersession: another question is the live card for this matter. `by` names it.
SUPERSEDED_BY = "superseded_by"


def stamp(reason: str = "", by: str = "") -> dict:
    """One event stamp — `{"ts", "reason"}`, plus `by` for a supersession."""
    note = str(reason or "").strip()
    return {"ts": now_iso(), "reason": note, **({"by": str(by)} if by else {})}


def withdrawn(obj: object) -> bool:
    """True when this record / API row was withdrawn by the routine that asked."""
    return isinstance(obj, dict) and bool(obj.get(WITHDRAWN))


def carrier_of(obj: dict) -> str:
    """The qid that took this matter over, or "" — what makes the history row navigable."""
    event = obj.get(SUPERSEDED_BY)
    return str(event.get("by") or "") if isinstance(event, dict) else ""
