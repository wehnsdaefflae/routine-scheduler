"""What the console reads off the health stream: the blocked-work fold, one routine's
partial-finish split, and the newest records by name.

A blocked row's magnitude is in ONE of two units, named on the row as `kind`: an incident
carries how many times it happened, a standing condition how long it has stood — its writer
files one row a day while one fact holds, so counting those rows would measure daemon uptime.
The two are reported apart and never added. Every fold resolves `run_corrected` first, and
reads the shared parsed list without mutating it.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Protocol

from . import correction, stream
from .vocab import BLOCKED_EVENTS, ENDING_EVENTS, INCIDENT, STANDING, kind, subject_kind

#: How many records `recent_events` hands back by default, and at most: a screenful, and what
#: one JSON answer can carry without becoming the file it is a view of.
DEFAULT_LIMIT = 100
MAX_LIMIT = 2000


class Instance(Protocol):
    """Whatever knows where the instance's routines live — a `ServerConfig` in practice, named
    by the one attribute read here so the health stream stays below `config`.
    """

    @property
    def routines_home(self) -> Path: ...


def blocked_fleet(server: Instance, *, days: int = stream.DEFAULT_WINDOW_DAYS) -> dict:
    """What the fleet did not do in the last `days`: one row per (event, subject), newest
    first, with its first and last stamp, the newest `detail`, and its magnitude in the unit
    its `kind` names — `count` for an incident, `standing_hours` and NO count for a standing
    condition (a condition filed once reads 0.0: one sighting, no span yet).

    The payload reports `incident_total` (occurrences across incident rows) and
    `standing_rows` (conditions standing) and no single total; both are 0 on a healthy
    instance. `subject` is the event's `routine` field as written: a routine slug, a lane id
    (opaque — resolve it against the lane store), or empty for an instance fact; `subject_kind`
    says which (`vocab.SUBJECT_KINDS`), so no reader keeps a list of event names.
    """
    days = stream.clamp_days(days)
    opened = stream.since(days)
    rows: dict[tuple[str, str], dict] = {}
    span: dict[tuple[str, str], tuple[datetime, datetime]] = {}   # (first, last) instants
    filings: dict[tuple[str, str], int] = {}
    corrected = correction.corrections(server.routines_home)
    for when, raw in stream.window(server.routines_home, BLOCKED_EVENTS, opened):
        rec = correction.resolve(raw, when, corrected)
        if rec is None:
            continue
        key = (str(rec.get("event")), str(rec.get("routine") or ""))
        ts, detail = str(rec.get("ts") or ""), str(rec.get("detail") or "")
        row = rows.get(key)
        if row is None:
            rows[key] = {"event": key[0], "means": BLOCKED_EVENTS[key[0]], "subject": key[1],
                         "kind": kind(key[0]), "subject_kind": subject_kind(key[0]),
                         "first_ts": ts, "last_ts": ts, "detail": detail,
                         "corrected": bool(rec.get("corrected"))}
            span[key] = (when, when)
            filings[key] = 1
            continue
        row["corrected"] = row["corrected"] or bool(rec.get("corrected"))
        filings[key] += 1
        first, last = span[key]
        if when < first:
            first, row["first_ts"] = when, ts
        if when >= last:
            last, row["last_ts"], row["detail"] = when, ts, detail
        span[key] = (first, last)
    for key, row in rows.items():
        if row["kind"] == STANDING:
            first, last = span[key]
            row["standing_hours"] = round((last - first).total_seconds() / 3600, 1)
        else:
            row["count"] = filings[key]
    ordered = [rows[k] for k in sorted(rows, key=lambda k: (span[k][1], k[0]), reverse=True)]
    return {"window_days": days, "since": opened.isoformat(),
            "incident_total": sum(r["count"] for r in ordered if r["kind"] == INCIDENT),
            "standing_rows": sum(1 for r in ordered if r["kind"] == STANDING),
            "rows": ordered, "vocabulary": dict(BLOCKED_EVENTS)}


def budget_endings(server: Instance, slug: str, *,
                   days: int = stream.DEFAULT_WINDOW_DAYS) -> dict:
    """How this routine's partial finishes ended in the last `days`: `budget_exhausted` counts
    the ones a budget forced, `run_partial` the ones the model chose with budget to spare —
    the usage stream files both as `partial`. `last_detail` is the newest ending's, which
    names the budget.

    `corrected` counts the legs that ended here whose run was then resumed and finished `ok`:
    they leave the other two counts, since they no longer say how the RUN ended.
    """
    days = stream.clamp_days(days)
    counts = dict.fromkeys(ENDING_EVENTS, 0)
    corrected_runs = correction.corrections(server.routines_home)
    corrected = 0
    last_detail, last_ts, newest = "", "", None
    for when, rec in stream.window(server.routines_home, ENDING_EVENTS, stream.since(days)):
        if str(rec.get("routine") or "") != slug:
            continue
        if correction.superseded(rec, when, corrected_runs):
            corrected += 1
            continue
        counts[str(rec["event"])] += 1
        if newest is None or when >= newest:
            newest, last_ts = when, str(rec.get("ts") or "")
            last_detail = str(rec.get("detail") or "")
    return {"window_days": days, **counts, "corrected": corrected,
            "last_ts": last_ts, "last_detail": last_detail}


def recent_events(server: Instance, *, limit: int = DEFAULT_LIMIT,
                  routine: str = "", event: str = "") -> dict:
    """The newest `limit` records of the stream itself, newest first — a filter, not a fold:
    `routine` and `event` narrow by exact name, and every event the writers produce is visible.

    `total` counts everything that matched, so a bounded answer says what it left out. There
    is no window: an event is asked for by name here, and the last one of its kind is wanted
    however old it is.
    """
    limit = max(1, min(int(limit), MAX_LIMIT))
    rows = [rec for rec in stream.health_records(server.routines_home)
            if (not routine or str(rec.get("routine") or "") == routine)
            and (not event or str(rec.get("event") or "") == event)]
    # `rows` may BE the shared list, so the newest slice is copied, never reversed in place.
    return {"events": list(reversed(rows[-limit:])), "total": len(rows), "limit": limit}
