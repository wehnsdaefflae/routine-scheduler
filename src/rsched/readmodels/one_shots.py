"""The one-shot fires the dashboard's week strip draws, read from both stores that hold them.

The hook stream decides and the request spool is a floor under it: arming writes the stream best
effort, so a request only the spool holds is served anyway, and no reading can lose an armed
fire. A disagreement either way is filed as `hook_stream_diverged`, by REQUEST id, never by
instant: two requests for one minute are two, and the id can be found in both stores. FIRING is
untouched: the daemon consumes the spool's request file.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core.stamps import instant
from rsched.health.log import log_health_event
from rsched.scheduling import schedule_once

from . import hook_activity

log = logging.getLogger(__name__)

DIVERGED_EVENT = "hook_stream_diverged"

#: At most this many request ids are named per direction in one event's detail.
_NAMED = 12


def week_one_shots(server: ServerConfig, slugs: list[str], start: datetime,
                   end: datetime) -> dict[str, list[str]]:
    """`{slug: [ISO instant…]}` inside [start, end), a key for every slug asked for. A stream
    that cannot be read degrades to the spool's own answer.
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
    # where both hold a request, the stream's instant is the one served
    return {slug: sorted({**spool[slug], **stream.get(slug, {})}.values()) for slug in slugs}


def spool_fires(routines_home: Path, slug: str, start: datetime,
                end: datetime) -> dict[str, str]:
    """`{request id: ISO instant}` for `slug`'s armed requests inside [start, end)."""
    out: dict[str, str] = {}
    for path in schedule_once.pending_requests(routines_home, slug):
        record = schedule_once.read_request(path)
        if not record.get("active", True):
            continue
        when = _in_window(str(record.get("fire_at") or ""), start, end)
        if when:
            out[str(record.get("id") or "")] = when
    return out


def stream_fires(server: ServerConfig, start: datetime,
                 end: datetime) -> dict[str, dict[str, str]]:
    """`{slug: {request id: ISO instant}}`: the stream's pending one-shots inside [start, end).
    `next_fires` returns overdue ones however old, so the window is applied here as well.
    """
    now = datetime.now(UTC)
    horizon_h = max(1, int((end - now).total_seconds() // 3600) + 1)
    out: dict[str, dict[str, str]] = {}
    for row in hook_activity.next_fires(server, now=now, horizon_h=horizon_h):
        when = _in_window(row["fires_at"], start, end)
        if when:
            out.setdefault(row["routine"], {})[row["hook"]] = when
    return out


def compare(spool: dict[str, dict[str, str]],
            stream: dict[str, dict[str, str]]) -> tuple[list[str], list[str]]:
    """`(only in the spool, only in the stream)` as sorted `slug/id` strings."""
    def flat(rows: dict[str, dict[str, str]]) -> set[str]:
        return {f"{slug}/{hook_id}" for slug, ids in rows.items() for hook_id in ids}

    spooled, streamed = flat(spool), flat(stream)
    return sorted(spooled - streamed), sorted(streamed - spooled)


def _in_window(raw: str, start: datetime, end: datetime) -> str:
    """`raw` as a UTC ISO instant when it falls inside [start, end), else ""."""
    when = instant(raw)
    if when is None or not start <= when < end:
        return ""
    return when.astimezone(UTC).isoformat()


def _file_divergence(routines_home: Path, only_spool: list[str],
                     only_stream: list[str]) -> None:
    """File the one event, naming the ids. Best effort: a diagnostic may not fail a page."""
    parts = []
    if only_spool:
        parts.append(f"{len(only_spool)} armed one-shot(s) the stream's fold cannot see "
                     f"({', '.join(only_spool[:_NAMED])}) — `scheduleproj.record_armed` is "
                     f"best-effort, so a failed write leaves the spool ahead")
    if only_stream:
        parts.append(f"{len(only_stream)} pending row(s) in the stream the spool no longer "
                     f"holds ({', '.join(only_stream[:_NAMED])}) — a "
                     f"`fired`/`cancelled`/`skipped` row never landed, or a request file was "
                     f"removed outside `schedule_once.cancel`")
    detail = ("the week strip's one-shots: the spool and the hook stream disagree. "
              + "; ".join(parts)
              + ". The strip draws both readings, so nothing armed is missing from it, but a "
                "row only the stream holds will not fire: the daemon fires from the SPOOL")
    try:
        log_health_event(routines_home, DIVERGED_EVENT, routine="", run_id="", detail=detail,
                         only_in_spool=len(only_spool), only_in_stream=len(only_stream))
    except Exception:
        log.warning("schedule-parity: the divergence event could not be filed")
    log.warning("schedule-parity: %s", detail)
