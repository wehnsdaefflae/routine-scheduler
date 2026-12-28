"""The tick loop: which routine or lane is due, and what the daemon starts by itself.

The fire table is derived from the routine catalog, which is rescanned from disk, so an edited
routine.yaml takes effect without a restart. A missed fire is SKIPPED, whatever the reason, and
only recorded (`missed_fires`). Under a global pause the table keeps advancing while nothing on it
fires. The managers ticked here turn spooled requests into runs, and upkeep runs beside the tick
(`upkeep`), so nothing slow holds a fire.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime

from rsched.config import ServerConfig
from rsched.core.ids import now_iso
from rsched.daemon.background.detached import DetachedManager
from rsched.daemon.managers.schedule_once import OneShotManager
from rsched.daemon.managers.triggers import TriggerManager
from rsched.fleet import lane_runs, lanes
from rsched.health.log import log_health_event
from rsched.machines import mounts
from rsched.runs import registry, retirement
from rsched.scheduling import firetimes, pause

from . import missed_fires, restart, runner_reap
from .events import EventBus
from .lane_chains import LaneRunManager
from .reap import boot_event, orphan_cause, resume
from .runner import Runner
from .upkeep import Upkeep

log = logging.getLogger("rsched.scheduler")

TICK_S = 5.0


def _now() -> datetime:
    return datetime.now(UTC)


class Scheduler:
    """Owns the catalog, the fire tables of routines and lanes, and the managers; hands what is
    due to the Runner.
    """

    def __init__(self, server: ServerConfig, runner: Runner, bus: EventBus):
        self.server = server
        self.runner = runner
        self.bus = bus
        self.detached = DetachedManager(server, runner)
        self.triggers = TriggerManager(server, runner)
        self.oneshots = OneShotManager(server, runner)
        self.lane_runs = LaneRunManager(server, runner)
        self.upkeep = Upkeep(server, self)
        self.catalog: dict[str, registry.RoutineInfo] = {}
        self.next_fires: dict[str, datetime] = {}
        # A lane with a cron of its own fires as a chain, and its members' own crons are
        # suppressed meanwhile. A routine is in at most one lane, so it has one fire path.
        self.scheduled_lanes: list[dict] = []
        self.suppressed_members: set[str] = set()
        self.lane_next_fires: dict[str, datetime] = {}
        self._fire_table = missed_fires.PersistedFireTable(server)
        self._last_scan = 0.0
        self._shutting_down = False
        self._deferred_logged = False
        self._idle_since: float | None = None   # monotonic; None while a run is active
        self.started = now_iso()   # process birth: a restart is visible as a changed value
        self.booted = asyncio.Event()   # set once `_boot` is done (`readmodels/warmer` waits)

    # -- the fire tables --------------------------------------------------------------------

    def rescan(self) -> None:
        """Derive the catalog and both fire tables from disk. A fire that came due since the last
        tick is still owed, so its entry is kept rather than recomputed past.
        """
        self.catalog = registry.scan(self.server)
        now = _now()
        self.scheduled_lanes = [lane for lane in lanes.list_lanes(self.server.routines_home)
                                if lane["cron"]]
        self.suppressed_members = {slug for lane in self.scheduled_lanes
                                   for slug in lanes.member_slugs(lane)}
        fires: dict[str, datetime] = {}
        for slug, info in self.catalog.items():
            if slug in self.suppressed_members:
                continue
            if not info.fireable:
                # Retirement is derived from the finish line and never written, so editing the
                # line brings the routine back. When the CALENDAR reached it no run asked to
                # make it permanent, so the card is queued here.
                if info.retired and info.cfg.enabled:
                    retirement.propose(self.server, slug, info.cfg.name)
                continue
            fire = firetimes.next_fire(info.cfg, now)
            if fire is not None:
                fires[slug] = _still_owed(self.next_fires.get(slug), now) or fire
        self.next_fires = fires
        lane_fires: dict[str, datetime] = {}
        for lane in self.scheduled_lanes:
            fire = firetimes.next_fire(lanes.schedulable(lane), now)
            if fire is not None:
                lane_fires[lane["id"]] = (
                    _still_owed(self.lane_next_fires.get(lane["id"]), now) or fire)
        self.lane_next_fires = lane_fires

    async def _fire_due_routines(self, now: datetime, *, is_paused: bool) -> None:
        for slug, due in _due(self.next_fires, now):
            info = self.catalog.get(slug)
            if info is None:
                self.next_fires.pop(slug, None)
                continue
            self.next_fires[slug] = firetimes.next_fire(info.cfg, now) or due
            if is_paused:
                log.info("scheduling paused — skipped due fire of %r", slug)
                missed_fires.routine_fire_paused(self.server, slug, info.cfg.cron, due,
                                                 self.next_fires[slug])
                continue
            await self.runner.fire(info.cfg, reason="schedule")

    def _arm_due_lanes(self, now: datetime, *, is_paused: bool) -> None:
        """Arm the chain of every due lane; `LaneRunManager` fires its members. A lane whose last
        chain is still in flight skips this fire, as a routine still running does.
        """
        for lane_id, due in _due(self.lane_next_fires, now):
            lane = next((x for x in self.scheduled_lanes if x["id"] == lane_id), None)
            if lane is None:
                self.lane_next_fires.pop(lane_id, None)
                continue
            self.lane_next_fires[lane_id] = (
                firetimes.next_fire(lanes.schedulable(lane), now) or due)
            if is_paused:
                log.info("scheduling paused — skipped due lane fire of %r", lane_id)
                missed_fires.lane_fire_paused(self.server, lane, due,
                                              self.lane_next_fires[lane_id])
                continue
            home = self.server.routines_home
            rec = lane_runs.arm(home, lane, armed_by="schedule",
                                default_on_failure=lanes.default_on_failure(home))
            if rec is None:
                log.info("lane fire skipped — chain still in flight lane=%s", lane_id)
                log_health_event(
                    home, "lane_fire_refused", routine=lane_id, run_id="",
                    detail="due scheduled lane fire skipped - previous chain "
                           "still in flight (a wedged chain starves every later fire)")
            else:
                log.info("lane fire armed lane=%s members=%d", lane_id,
                         len(rec.get("members") or []))

    # -- boot and loop ----------------------------------------------------------------------

    def _log_loop_failure(self, what: str, exc: Exception) -> None:
        """Log and file a scheduling pass that raised, at boot as in the loop. It must not end
        `run_forever`: the console would keep serving while nothing ever fired again.
        """
        log.error("scheduler %s failed — continuing", what, exc_info=exc)
        try:
            log_health_event(self.server.routines_home, "scheduler_tick_error",
                             routine="(daemon)", run_id="",
                             detail=f"scheduler {what} raised; see daemon log")
        except Exception:   # the guard itself must never take the loop down
            pass

    def _recover_orphans(self, resumable: list[resume.RestartOrphan]) -> int:
        """Close out every run the previous process left claiming to be alive; how many. All
        three homes go through ONE pass, because reading the shutdown mark consumes it.
        """
        catalog = {
            **{f"routines:{slug}": info for slug, info in self.catalog.items()},
            **{f"conversations:{slug}": info for slug, info in
               registry.scan(self.server, self.server.conversations_home).items()},
            **{f"background:{slug}": info for slug, info in
               registry.scan(self.server, self.server.background_home).items()},
        }
        return runner_reap.recover_orphans(self.runner, catalog, resumable)

    async def _boot(self) -> None:
        """Everything that happens once, before the first tick, then `booted`. What the downtime
        missed is recorded and never made up; a run the restart killed is re-opened.
        """
        try:
            self._fire_table.report_missed(_now())
            await asyncio.to_thread(self.rescan)
            # Warmed in threads: the orphan pass below scans these homes on the loop.
            for home in (self.server.conversations_home, self.server.background_home):
                await asyncio.to_thread(registry.scan, self.server, home)
        except Exception as exc:
            self._log_loop_failure("boot rescan", exc)
        await self.upkeep.publish_machine_settings()    # a run re-opened below may need them
        fixed, resumable = 0, list[resume.RestartOrphan]()
        try:
            fixed = self._recover_orphans(resumable)
        except Exception as exc:
            self._log_loop_failure("boot orphan recovery", exc)
        woke = resume.resume_all(self.runner, resumable)
        # The orphan pass consumed the mark, so its reason is read off the orphans.
        why = resumable[0].why if resumable else orphan_cause.UNRECORDED
        boot_event.log_boot_reap(self.server.routines_home, fixed, woke, why)
        # A mark describes ONE exit; left by a boot with no orphan, the next crash would read it.
        restart.clear_shutdown_mark(self.server.routines_home)
        await self.detached.reconcile()
        mounts.sweep_stale_mount_keys()
        self.upkeep.refresh_limits()
        self.upkeep.refresh_machine_queues()
        if fixed:
            try:
                await asyncio.to_thread(self.rescan)
            except Exception as exc:
                self._log_loop_failure("boot rescan", exc)
        self.booted.set()

    async def run_forever(self) -> None:
        await self._boot()
        loop = asyncio.get_running_loop()
        self._last_scan = loop.time()
        log.info("scheduler up: %d routines, next fires: %s", len(self.catalog),
                 {s: t.isoformat(timespec="minutes") for s, t in self.next_fires.items()})
        while True:
            await asyncio.sleep(TICK_S)
            try:
                if await self._tick_once(loop):
                    await self._start_due_work()
            except Exception as exc:
                self._log_loop_failure("tick", exc)

    async def _tick_once(self, loop: asyncio.AbstractEventLoop) -> bool:
        """The tick's preamble: the restart decision, then a rescan when one is due. False when
        the daemon is shutting down and must start nothing.
        """
        if self._maybe_restart():
            return False
        if loop.time() - self._last_scan >= self.server.registry_rescan_s:
            await asyncio.to_thread(self.rescan)
            self._last_scan = loop.time()
        return True

    async def _start_due_work(self) -> None:
        """Everything one tick starts. The pause is read once, so a tick acts on one answer."""
        now = _now()
        is_paused = pause.paused(self.server)
        await self._fire_due_routines(now, is_paused=is_paused)
        self._arm_due_lanes(now, is_paused=is_paused)
        self._fire_table.persist(self.next_fires, self.lane_next_fires)
        # Ticked under a pause too: this manager holds its own starting phases, and a one-shot
        # that comes due is skipped rather than kept.
        await self.detached.tick()
        await self.oneshots.tick(self.catalog, paused=is_paused)
        if not is_paused:
            await self.triggers.tick(self.catalog)
            await self.lane_runs.tick(self.catalog)
        self.upkeep.start()

    def _maybe_restart(self) -> bool:
        """Drive a requested restart; True once the daemon is shutting down. Until then a pending
        restart blocks no start: it waits for `restart.RESTART_IDLE_S` with nothing active.
        """
        if self._shutting_down:
            return True
        requested = restart.restart_requested(self.server)
        active = self.runner.active_states()
        now = time.monotonic()
        if active:
            self._idle_since = None
        elif self._idle_since is None:
            self._idle_since = now
        idle_long_enough = (self._idle_since is not None
                            and now - self._idle_since >= restart.RESTART_IDLE_S)
        action = restart.restart_action(requested, active, idle_long_enough)
        if action == "idle":
            self._deferred_logged = False
            return False
        if action in ("defer", "wait"):
            if not self._deferred_logged:
                log.info("restart requested — scheduling normally until idle for %ds, then "
                         "restarting (a restart never blocks starting a run or conversation)",
                         restart.RESTART_IDLE_S)
                self._deferred_logged = True
            return False
        self.runner.draining = True   # refuses a fire racing the SIGTERM
        self._shutting_down = True
        restart.clear_request(self.server)
        restart.trigger_shutdown(self.server)
        return True

    def snapshot(self) -> dict:
        """The daemon's state for /api/status and the dashboard."""
        return {
            "routines": len(self.catalog),
            **self.runner.active_view(),
            "next_fires": {s: t.isoformat() for s, t in sorted(self.next_fires.items())},
            "lane_next_fires": {lane_id: t.isoformat()
                                for lane_id, t in sorted(self.lane_next_fires.items())},
            "draining": self.runner.draining,
            "started": self.started,
            "restart_requested": restart.restart_requested(self.server),
            "paused": pause.paused(self.server),
            "paused_by": pause.holders(self.server),
        }


def _due(table: dict[str, datetime], now: datetime) -> list[tuple[str, datetime]]:
    """The entries of a fire table due by `now`, listed first because firing rewrites the table."""
    return [(key, due) for key, due in table.items() if now >= due]


def _still_owed(previous: datetime | None, now: datetime) -> datetime | None:
    """`previous` when that fire has come due and nobody has fired it yet."""
    return previous if previous is not None and previous <= now else None
