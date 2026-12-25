"""The record of every due fire nobody fired: one the global pause dropped, and one that came due
while the daemon was down.

A missed fire is SKIPPED, never made up, so the record is all that is left of it. Each pause row
carries the subject's `cron` and `next_fire`, because what a skip costs is the cron interval, not
the length of the pause. The scheduler's fire table lives in memory, so it is persisted here for
the next boot to learn what the downtime slept through.
"""

from __future__ import annotations

import logging
from datetime import datetime

from rsched.config import ServerConfig
from rsched.core.paths import atomic_write_json, read_json
from rsched.health.log import log_health_event

log = logging.getLogger("rsched.daemon.missed_fires")


class PersistedFireTable:
    """`.control/fire-table.json`: when each routine and each lane next fires, as last known."""

    def __init__(self, server: ServerConfig):
        self.home = server.routines_home
        self.path = self.home / ".control" / "fire-table.json"
        self._written: dict | None = None   # so a tick that changed nothing writes nothing

    def persist(self, fires: dict[str, datetime], lane_fires: dict[str, datetime]) -> None:
        """Write the table when it differs from the last one written. Best-effort: a failed write
        costs only the record of a fire missed during the next downtime.
        """
        table = {"routines": {s: t.isoformat() for s, t in sorted(fires.items())},
                 "lanes": {lane: t.isoformat() for lane, t in sorted(lane_fires.items())}}
        if table == self._written:
            return
        try:
            atomic_write_json(self.path, table)
            self._written = table
        except OSError:
            log.warning("fire table not persisted", exc_info=True)

    def report_missed(self, now: datetime) -> int:
        """At boot: file one event per persisted fire already due at `now`; how many there were.
        The first tick then rewrites the table.
        """
        table = read_json(self.path, {})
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
                    self.home, event, routine=str(key), run_id="", due=due.isoformat(),
                    detail=f"fire due {due.isoformat()} came while the daemon was down - it is "
                           "not made up (D237); the next one runs on the cron")
        return missed


def routine_fire_paused(server: ServerConfig, slug: str, cron: str, due: datetime,
                        next_fire: datetime) -> None:
    """Record that the pause skipped the fire of routine `slug` due at `due`."""
    log_health_event(
        server.routines_home, "fire_paused", routine=slug, run_id="",
        detail=f"due fire ({due.isoformat()}) skipped because scheduling is paused - it is "
               f"not made up (D237); {slug} next runs on its cron",
        cron=cron, next_fire=next_fire.isoformat())


def lane_fire_paused(server: ServerConfig, lane: dict, due: datetime,
                     next_fire: datetime) -> None:
    """Record that the pause skipped the fire of `lane` due at `due`, keyed on the lane id."""
    log_health_event(
        server.routines_home, "lane_fire_paused", routine=lane["id"], run_id="",
        detail=f"{lane.get('name') or lane['id']}: due lane fire ({due.isoformat()}) skipped "
               f"because scheduling is paused - it is not made up (D237), so the next one is "
               f"a whole cron interval away",
        cron=str(lane.get("cron") or ""), next_fire=next_fire.isoformat())
