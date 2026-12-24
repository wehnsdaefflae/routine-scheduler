"""The one-shot spool and the hook stream, COMPARED — and the STREAM is now what is served.

`scheduleproj` put every armed one-shot on the stream as a `schedule` hook, and
`readmodels/hook_activity.next_fires` folds those rows into "what fires next" for the whole
instance. The week strip (`web/api_schedule.schedule_week`) answered the same question from the
SPOOL, per routine, for its whole life; switching that read to the fold is the D152 campaign's
last step, and the order attached to it staged the switch behind *a week of the parity check
running in report-only mode*. That week ran, and the switch is made.

**What the week actually established, said honestly, because it bears on how much the switch
rests on measurement.** The check filed no divergence in the seven days it ran — but no one-shot
was armed in that window either (the stream held one arming row in its entire history at the
time of the switch), so the clean week is clean VACUOUSLY: the comparison had almost nothing to
compare, and a second week would produce the same nothing. What makes the switch safe is
therefore not the measurement but the shape the order itself prescribes, below.

**The stream decides, and the spool is a floor under it.** A request the spool holds and the
fold cannot see is SERVED FROM THE SPOOL and filed as a divergence — so no reading of this
route can lose a one-shot, which is the failure that would matter (`record_armed` is
best-effort by design, so a failed write leaves the spool ahead). The other direction is served
as the stream says, per the order: a pending row the spool no longer holds draws a fire that
cannot happen, visibly and with its id filed, rather than being quietly suppressed. FIRING is
untouched either way — the daemon consumes the request file, and that consumption is the
non-repeating guarantee.

**The comparison is on the hook ID, never on the instants.** The id is the spool request's own
id (`scheduleproj.hook_of_request` carries it through, and `request_of_hook` inverts it), so two
readings disagreeing is a statement about a REQUEST — nameable, greppable in both stores. A
comparison of instant lists would say "the readings differ" and leave the repair to guesswork,
and it would call two one-shots armed for the same minute one row.

**Both directions are a shortfall, and they are different repairs.**

* `only_in_spool` — the stream LOST a request: `record_armed` is best-effort by design (a
  diagnostic may never stop a one-shot being armed), so a failed write leaves the spool holding
  a fire the fold cannot see. After the switch, that fire disappears from the strip.
* `only_in_stream` — the stream kept a request the spool no longer holds: the arming row is
  there with no terminal row after it, because a `fired` · `cancelled` · `skipped` write failed
  the same best-effort way, or the request file was removed by something that is not
  `schedule_once.cancel`. After the switch, the strip draws a fire that cannot happen.

Firing is untouched and stays untouched: the daemon consumes the request file, and that
consumption is the non-repeating guarantee.

The event is filed under the name the design order gives it, `hook_stream_diverged`, and it is
repeat-governed (`health_cooldown`) because this check runs on a POLLED surface — the dashboard
opens as often as the operator opens it, and a standing disagreement is one fact, not one fact
per page load.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path

from rsched.core.stamps import instant
from rsched.health.health_events import log_health_event
from rsched.scheduling import schedule_once

log = logging.getLogger(__name__)

#: The event name the design order names. One name, both directions: the detail says which, and
#: a reader filtering the health stream wants every disagreement between these two stores.
DIVERGED_EVENT = "hook_stream_diverged"


def _in_window(raw: str, start: datetime, end: datetime) -> str:
    """`raw` as a UTC ISO instant when it falls inside [start, end), else "".

    Parsed through `readmodels.stamps.instant` — the one place two moments are compared — and
    normalised to UTC, because the spool stores whatever offset the arming side wrote.
    """
    when = instant(raw)
    if when is None:
        return ""
    when = when.astimezone(UTC)
    return when.isoformat() if start <= when < end else ""


def spool_fires(routines_home: Path, slug: str, start: datetime,
                end: datetime) -> dict[str, str]:
    """`{request id: ISO instant}` for `slug`'s armed one-shots inside [start, end).

    This is the reading the week strip has always served; it lives here now because this module
    owns the comparison, and a route that serves one of two readings should not also be the
    place either reading is implemented.
    """
    out: dict[str, str] = {}
    for path in schedule_once.pending_requests(routines_home, slug):
        record = schedule_once.read_request(path)
        if not record.get("active", True):
            continue
        when = _in_window(str(record.get("fire_at") or ""), start, end)
        if when:
            out[str(record.get("id") or "")] = when
    return out


def stream_fires(server, start: datetime, end: datetime) -> dict[str, dict[str, str]]:
    """`{slug: {hook id: ISO instant}}` — the stream's pending one-shots inside [start, end).

    Read through `readmodels.hook_activity.next_fires`, never through a second fold of the
    stream: the lifecycle has to be folded away BEFORE the window is applied, or every one-shot
    that ever fired reads as pending, and that fold already exists with its own tests. The
    horizon asked for is the window's own far edge, and `next_fires` hands back the overdue
    pending rows as well, so the filter here is the only thing that bounds the result.

    Imported where it is used rather than at module scope: `hook_activity` imports this package,
    and the comparison is a leaf nothing in `hooks` imports back.
    """
    from . import hook_activity

    now = datetime.now(UTC)
    horizon_h = max(1, int((end - now).total_seconds() // 3600) + 1)
    out: dict[str, dict[str, str]] = {}
    for row in hook_activity.next_fires(server, now=now, horizon_h=horizon_h):
        when = _in_window(str(row.get("fires_at") or ""), start, end)
        if when:
            out.setdefault(str(row.get("routine") or ""), {})[str(row.get("hook") or "")] = when
    return out


def compare(spool: dict[str, dict[str, str]],
            stream: dict[str, dict[str, str]]) -> tuple[list[str], list[str]]:
    """`(only_in_spool, only_in_stream)` as `slug/id` strings, sorted — the whole verdict.

    Pure, so the property under measurement is testable without a spool, a stream or a clock.
    """
    def flat(rows: dict[str, dict[str, str]]) -> set[str]:
        return {f"{slug}/{hook_id}" for slug, ids in rows.items() for hook_id in ids}

    only_spool = flat(spool) - flat(stream)
    only_stream = flat(stream) - flat(spool)
    return sorted(only_spool), sorted(only_stream)


def _file_divergence(routines_home: Path, only_spool: list[str],
                     only_stream: list[str]) -> None:
    """File the one event, naming the ids. Best-effort: a diagnostic may never be the reason a
    page fails to render, so every failure here is swallowed down to a log line.
    """
    parts = []
    if only_spool:
        parts.append(f"{len(only_spool)} armed one-shot(s) the stream's fold cannot see "
                     f"({', '.join(only_spool[:12])}) — `scheduleproj.record_armed` is "
                     f"best-effort, so a failed write leaves the spool ahead")
    if only_stream:
        parts.append(f"{len(only_stream)} pending row(s) in the stream the spool no longer "
                     f"holds ({', '.join(only_stream[:12])}) — a `fired`/`cancelled`/`skipped` "
                     f"row never landed, or a request file was removed outside "
                     f"`schedule_once.cancel`")
    detail = ("the week strip's one-shots: the spool and the hook stream disagree. "
              + "; ".join(parts)
              + ". The SPOOL is what is served and what fires, so nothing is wrong on the "
                "dashboard; this is the parity check the D152 read switch is staged behind")
    try:
        log_health_event(routines_home, DIVERGED_EVENT, routine="", run_id="", detail=detail,
                         only_in_spool=len(only_spool), only_in_stream=len(only_stream))
    except Exception:
        log.warning("schedule-parity: the divergence event could not be filed")
    log.warning("schedule-parity: %s", detail)


def week_one_shots(server, slugs: list[str], start: datetime,
                   end: datetime) -> dict[str, list[str]]:
    """`{slug: [ISO instant…]}` for every slug in `slugs` — what the strip serves, now read
    from the STREAM with the spool filling anything the fold cannot see.

    The switch the D152 campaign ends on. The stream decides, and the comparison that used to
    be report-only is now what makes the switch safe rather than what postpones it: a request
    the spool holds and the fold does not is SERVED FROM THE SPOOL and filed as a divergence,
    so no reading of this route can lose a one-shot. That is `reportread`'s rule, which the
    report ledger's own read half was built on.

    Both readings are still taken on every read, and that is deliberate: the fold alone would
    silently drop a fire whose `record_armed` write failed — best-effort by design — and the
    whole point of the cutover order was that the stream becomes the answer without becoming
    the only thing that can answer.

    One call per week-strip read: the spool is scanned per slug exactly as before, and the
    stream is folded once for the whole instance (memoized on the file's fingerprint), so both
    readings together cost one parse per append rather than one per routine.

    A failure inside the stream's reading cannot take the route down: it falls back to the
    spool's own answer, which is what this route served for its whole life before the switch,
    and says so in the log. FIRING is untouched and stays untouched — the daemon consumes the
    request file, and that consumption is the non-repeating guarantee.
    """
    home = server.routines_home
    spool = {slug: spool_fires(home, slug, start, end) for slug in slugs}
    try:
        stream = stream_fires(server, start, end)
    except Exception:
        log.warning("schedule-parity: the stream could not be read — serving the spool",
                    exc_info=True)
        return {slug: sorted(ids.values()) for slug, ids in spool.items()}
    only_spool, only_stream = compare(spool, stream)
    if only_spool or only_stream:
        _file_divergence(home, only_spool, only_stream)
    return {slug: sorted(_served(spool.get(slug, {}), stream.get(slug, {})).values())
            for slug in slugs}


def _served(spool: dict[str, str], stream: dict[str, str]) -> dict[str, str]:
    """`{id: instant}` for ONE routine: the stream's rows, plus every spool row it lacks.

    The stream's instant wins where both hold an id — it is the served reading now — and the
    spool is a floor under it rather than a second opinion: the ids it adds are exactly the
    ones just filed as `only_in_spool`.
    """
    return {**spool, **stream}
