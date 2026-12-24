"""Fires that came due while the daemon was DOWN — recorded, never made up (F960, D237).

A fire missed to a pause is recorded (`fire_paused`), and so is one refused by an overrun; one
due while the daemon was not running left no trace at all, because the fire table starts empty
at boot and a restart therefore cannot know what it slept through. A lane that stopped firing
was then visible only as an ABSENCE of heartbeats.

So the scheduler persists its fire table (`persist`, written only when it changes) and the next
boot reads it (`report_missed`): every entry already due by then came due while nothing was
running, and becomes one `fire_missed` / `lane_fire_missed` event naming the due time. Nothing
is fired for it — the routine next runs on its cron, exactly as D237 orders.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core.paths import atomic_write_json, read_json
from rsched.health.health_events import log_health_event

log = logging.getLogger("rsched.firemiss")

#: The last table written, per table path, so an unchanged tick writes nothing.
_last: dict[str, dict] = {}


def table_path(server: ServerConfig) -> Path:
    return server.routines_home / ".control" / "fire-table.json"


def persist(server: ServerConfig, fires: dict[str, datetime],
            lane_fires: dict[str, datetime]) -> None:
    """Write the fire table when it differs from the last one written. Best-effort: a write
    that fails costs only the record of a fire missed during the NEXT downtime.
    """
    path = table_path(server)
    table = {"routines": {s: t.isoformat() for s, t in sorted(fires.items())},
             "lanes": {lane: t.isoformat() for lane, t in sorted(lane_fires.items())}}
    if _last.get(str(path)) == table:
        return
    try:
        atomic_write_json(path, table)
        _last[str(path)] = table
    except OSError:
        log.warning("fire table not persisted", exc_info=True)


def report_missed(server: ServerConfig, now: datetime) -> int:
    """One event per persisted fire that came due before `now` — while the daemon was down —
    then nothing more: the table is rewritten by the first tick. Returns how many.
    """
    table = read_json(table_path(server), {})
    missed = 0
    for section in ("routines", "lanes"):
        event = "fire_missed" if section == "routines" else "lane_fire_missed"
        rows = table.get(section) if isinstance(table, dict) else None
        for key, stamp in (rows if isinstance(rows, dict) else {}).items():
            try:
                due = datetime.fromisoformat(str(stamp))
            except ValueError:
                continue
            if due > now:
                continue
            missed += 1
            log_health_event(
                server.routines_home, event, routine=str(key), run_id="", due=due.isoformat(),
                detail=f"fire due {due.isoformat()} came while the daemon was down - it is "
                       "not made up (D237); the next one runs on the cron")
    return missed
