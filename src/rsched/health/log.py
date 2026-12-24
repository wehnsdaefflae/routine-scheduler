"""The health stream's ONE writer, and the latch that keeps a standing reading to one row.

Each line of `.control/health-events.jsonl` is one JSON object: `ts`, `event` (a name in
`vocab.EVENTS`), `routine`, `run_id`, `detail`, plus that event's own structured keys. An
incident is filed every time; an event in `vocab.REPEAT_COOLDOWN_HOURS` at most once per
(event, routine) per window, applied here so no call site can forget it. Writing never raises
into its caller, and a latch that cannot read its history files the event rather than
silencing the log.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl

from . import stream
from .vocab import REPEAT_COOLDOWN_HOURS

#: How much of a `detail` one row keeps.
DETAIL_MAX_CHARS = 500


def filed_within(routines_home: Path, event: str, routine: str, hours: float) -> bool:
    """Was `event` filed for `routine` inside the last `hours`? The newest matching row that
    names an instant decides.

    The durable form of "once per window while this holds": read back off the stream, so a
    restart remembers it. It suits a standing writer whose condition is re-derived whole on
    every sweep; one that must also notice the condition LIFTING inside the window, or that
    re-reports on a calendar day, needs its own memory. Fails open.
    """
    try:
        cutoff = datetime.now(UTC) - timedelta(hours=hours)
        for when, rec in reversed(stream.stamped(Path(routines_home))):
            if rec.get("event") == event and str(rec.get("routine") or "") == routine:
                return when >= cutoff
    except Exception:
        return False
    return False


def log_health_event(routines_home: Path, event: str, *, routine: str,
                     run_id: str, detail: str = "", **fields: object) -> None:
    """Append one event to the instance's health stream.

    `fields` are the event's own structured keys (`vocab.EVENTS[event].fields`); a None value
    is dropped rather than written, so a caller can pass an unknown reading without minting a
    null every reader must handle. A repeat-governed event already filed for this routine
    inside its window is dropped. Best-effort: an I/O error is swallowed, so logging never
    blocks the daemon or a run.
    """
    hours = REPEAT_COOLDOWN_HOURS.get(event)
    if hours is not None and filed_within(routines_home, event, routine, hours):
        return
    try:
        append_jsonl(stream.stream_path(routines_home), {
            "ts": now_iso(),
            "event": event,
            "routine": routine,
            "run_id": run_id,
            "detail": detail[:DETAIL_MAX_CHARS],
            **{k: v for k, v in fields.items() if v is not None},
        })
    except OSError:
        pass
