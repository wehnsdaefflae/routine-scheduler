"""Stamps as instants — the one way two recorded moments are compared.

`ids.now_iso` writes the host's local time with its offset and git writes the committer's, so
two stamps cannot be ordered as text: an offset moves a stamp across a UTC cutoff, and text
order REVERSES across a DST change. Every comparison goes through `instant`. A run-ts is not
handed to it — `fromisoformat` reads `20261001-080000` as a naive LOCAL time, though every
run-ts is UTC; `runs.registry.parse_run_ts` reads that form.
"""

from __future__ import annotations

from datetime import datetime


def instant(raw: object) -> datetime | None:
    """`raw` as an aware datetime, or None when it names no moment. A naive stamp is read in
    the host's zone — the zone `now_iso` writes in.
    """
    try:
        when = datetime.fromisoformat(str(raw or ""))
    except ValueError:
        return None
    return when if when.tzinfo else when.astimezone()


def at_or_after(stamp: object, cutoff: object) -> bool:
    """Is `stamp` the same moment as `cutoff` or a later one?

    A stamp that names no moment makes NO claim — False, never a text compare of the raw
    values. Only positive knowledge may flip a gate read through here: a corrupt marker read
    as "answered" hides a decision from the operator for good, while read as "not answered" it
    costs one click he can see.
    """
    a, b = instant(stamp), instant(cutoff)
    if a is None or b is None:
        return False
    return a >= b
