"""The cron scheduler: derives its fire table live from the routine catalog.

Every tick (5s) it checks due fires; every registry_rescan_s it rescans ~/routines IN A THREAD
(edits to routine.yaml take effect without restarts; a cold scan resolves roots on network shares,
seconds of it at boot, which on the loop held every request — 2026-11-21). NO catch-up (D237): a
fire missed for any reason is skipped — one missed while the daemon was DOWN is recorded
(`firemiss`). A fire finding its routine running is skipped and logged
(`overrun_skipped`); spooled webhook events become coalesced fires that QUEUE (triggers.py).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime

from rsched.config import ServerConfig
from rsched.core.ids import now_iso
from rsched.daemon.background.detached import DetachedManager
from rsched.daemon.managers.schedule_once import OneShotManager
from rsched.daemon.managers.triggers import TriggerManager
from rsched.daemon.watches.backup import BackupWatch
from rsched.daemon.watches.item_records import ItemRecordWatch
from rsched.daemon.watches.library import LibraryWatch
from rsched.daemon.watches.migration_deadlines import MarkerWatch
from rsched.daemon.watches.owed import OwedWatch
from rsched.fleet import lane_runs as lane_runs_store
from rsched.fleet import lanes
from rsched.health.log import log_health_event
from rsched.runs import registry
from rsched.scheduling import firetimes, pause

from . import firemiss, pause_skip, restart, runner_reap
from .events import EventBus
from .lane_runs import LaneRunManager
from .oauth_refresh import OAuthRefreshManager
from .reap import boot_event, orphan_cause, resume
from .runner import Runner

log = logging.getLogger("rsched.scheduler")

TICK_S = 5.0


class _TickSkip(Exception):  # noqa: N818 — a control-flow signal, not an error condition
    """Control flow only: the restart state machine says fire nothing this tick."""


def _now() -> datetime:
    return datetime.now(UTC)


class Scheduler:
    """The cron heart: rescans the catalog, computes next fires (`firetimes`, per-routine
    tz), hands due routines to the Runner, and snapshots its state for
    the UI.
    """

    def __init__(self, server: ServerConfig, runner: Runner, bus: EventBus):
        self.server = server
        self.runner = runner
        self.bus = bus
        # Detached background tasks (the `detach` action): daemon-managed processes that outlive a
        # conversation reply and report back on completion. Single writer of background_home;
        # ticked after the cron-fire loop like every manager below, not once a restart is closing.
        self.detached = DetachedManager(server, runner)
        # Event triggers (webhooks today): the web layer only spools events durably; this
        # manager turns them into coalesced fires at the tick (see daemon/managers/triggers.py).
        self.triggers = TriggerManager(server, runner)
        # One-shot time triggers: a request spool the web layer / the schedule_run action arm;
        # this manager fires each due request ONCE then consumes it (see
        # daemon/managers/schedule_once.py).
        self.oneshots = OneShotManager(server, runner)
        # Sequential lane fires (D53 Phase B): the web layer arms an ordered lane's chain
        # durably; this manager advances it one member per tick — fire, wait for terminal,
        # apply the on_failure policy, fire the next (see daemon/lane_runs.py).
        self.lane_runs = LaneRunManager(server, runner)
        # Credential upkeep: refresh expiring CONNECTIONS before they lapse (oauth_refresh.py).
        # The gateway's SUBSCRIPTION logins are deliberately not watched here — an endpoint is a
        # transport, and whose login serves a model is the gateway's own fact (docs/architecture.md
        # states what that costs).
        self.oauth = OAuthRefreshManager(server)
        # The library MOVES under its holders — a sync pull, a hand edit, a restored bundle — with
        # no writer to gate. This notices and files the breakage as a decision (watches/library.py).
        self.library = LibraryWatch(server)
        # Facts this product held and never READ about itself: the nightly snapshot (F602), a
        # migration deadline (F702), owed work, a live item dropped from report.json (watches/).
        self.backup = BackupWatch(server)
        self.markers = MarkerWatch(server)
        self.owed = OwedWatch(server, self)
        self.item_records = ItemRecordWatch(server)
        self.catalog: dict[str, registry.RoutineInfo] = {}
        self.next_fires: dict[str, datetime] = {}
        # D71: lanes with a cron of their own. A due lane fire ARMS the sequential chain (member 0
        # fires, the rest chain on completion — LaneRunManager); meanwhile every member of a
        # scheduled lane is SUPPRESSED from the routine fire table above, so one fire path exists
        # and nothing double-fires. A routine belongs to at most one lane (rsched.fleet.lanes),
        # which is what makes "one fire path" a fact rather than a hope.
        self.scheduled_lanes: list[dict] = []
        self.suppressed_members: set[str] = set()
        self.lane_next_fires: dict[str, datetime] = {}
        self._last_scan = 0.0
        self._shutting_down = False
        self._deferred_logged = False
        # A pending restart waits for a quiet gap instead of blocking new runs (restart.py): the
        # monotonic stamp of when runner.active last emptied, or None while a run is active.
        self._idle_since: float | None = None
        # One in-flight task per off-tick refresh (`_off_tick`): a slow box or provider can never
        # stack an attempt per tick on the loop's executor, and a running task always has an owner.
        self._off_tick_tasks: dict[str, asyncio.Task[None]] = {}
        self.started = now_iso()   # process birth — a restart is visible as a changed value
        self.booted = asyncio.Event()   # set once `_boot` is done (`readmodels/warmer` waits)

    def rescan(self) -> None:
        self.catalog = registry.scan(self.server)
        now = _now()
        # D71: a member of a SCHEDULED lane fires only through the lane's chain — its
        # own cron is suppressed while the membership lasts (removing the schedule or
        # leaving the lane restores it on the next rescan). Unscheduled lanes suppress
        # nothing. Read fresh each rescan, like the catalog.
        self.scheduled_lanes = [lane for lane in lanes.list_lanes(self.server.routines_home)
                                if lane["cron"]]
        self.suppressed_members = {slug for lane in self.scheduled_lanes
                                   for slug in lanes.member_slugs(lane)}
        fires: dict[str, datetime] = {}
        for slug, info in self.catalog.items():
            if slug in self.suppressed_members:
                continue
            if not info.fireable:
                # Switched off, or RETIRED — its finish line is reached, so the routine is
                # finished and gets no fire table entry at all. Retirement is derived from its
                # own finish line, never written: editing the finish line puts it back on the
                # next rescan; `enabled` is untouched. One card on the Decisions page makes
                # it permanent — queued here when the CALENDAR reached it (a date outcome or
                # the `until` date), since no run did (runs/retirement.py).
                if info.retired and info.cfg.enabled:
                    from rsched.runs.retirement import propose
                    propose(self.server, slug, info.cfg.name)
                continue
            nf = firetimes.next_fire(info.cfg, now)
            if nf is None:
                continue
            prev = self.next_fires.get(slug)
            # a fire that came due since the last tick is still owed — don't recompute past it
            fires[slug] = prev if (prev is not None and prev <= now) else nf
        self.next_fires = fires
        by_lane: dict[str, datetime] = {}
        for lane in self.scheduled_lanes:
            nf = firetimes.next_fire(lanes.schedulable(lane), now)
            if nf is None:
                continue
            prev = self.lane_next_fires.get(lane["id"])
            by_lane[lane["id"]] = prev if (prev is not None and prev <= now) else nf
        self.lane_next_fires = by_lane

    def _log_loop_failure(self, what: str, exc: Exception) -> None:
        """One bad pass must never kill scheduling for good — at BOOT as much as in the loop.

        An exception in a scheduling pass (a hand-edited lane tz reaching ZoneInfo, a disk-full
        stat, an sshfs blip) would otherwise unwind run_forever while the web UI kept serving —
        the daemon alive with its heart stopped, at boot nothing firing until a restart. Log it,
        flag it in the health stream, keep going — a later rescan recovers.
        """
        log.error("scheduler %s failed — continuing", what, exc_info=exc)
        try:
            log_health_event(self.server.routines_home, "scheduler_tick_error",
                             routine="(daemon)", run_id="",
                             detail=f"scheduler {what} raised; see daemon log")
        except Exception:   # the guard itself must never take the loop down
            pass

    def _recover_orphans(self, resumable: list[resume.RestartOrphan] | None = None) -> int:
        """Close out every run the previous process left claiming to be alive. Routines,
        conversations and background tasks go through ONE reap pass so all three read the same
        shutdown evidence (restart.read_shutdown_mark); home-qualified keys keep a slug that
        exists in two homes apart. `resumable` collects what a RESTART killed, to re-open (F746).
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
        """Everything that happens once, before the first tick: the catalog, the orphans the
        previous process left, the detached tasks it was delivering — then `booted`. Every step
        that can raise is guarded (`_log_loop_failure`); nothing missed is made up (D237).
        """
        try:   # every home warmed in threads first: the reap below scans them ON the loop
            firemiss.report_missed(self.server, _now())   # F960: what the downtime skipped
            await asyncio.to_thread(self.rescan)
            for home in (self.server.conversations_home, self.server.background_home):
                await asyncio.to_thread(registry.scan, self.server, home)
        except Exception as exc:
            self._log_loop_failure("boot rescan", exc)
        fixed, resumable = 0, list[resume.RestartOrphan]()
        try:
            fixed = self._recover_orphans(resumable)
        except Exception as exc:     # a full disk at boot is exactly when orphans exist
            self._log_loop_failure("boot orphan recovery", exc)
        woke = resume.resume_all(self.runner, resumable)   # F746: a restart is not an abort
        # the reap CONSUMED the shutdown mark, so its reason comes off the orphans it was written on
        why = resumable[0].why if resumable else orphan_cause.UNRECORDED
        boot_event.log_boot_reap(self.server.routines_home, fixed, woke, why)   # F799
        restart.clear_shutdown_mark(self.server.routines_home)   # a mark is ONE exit's evidence
        await self.detached.reconcile()
        from rsched.machines.mounts import (
            sweep_stale_mount_keys,  # crashed runs leave key dirs
        )
        sweep_stale_mount_keys()
        self._refresh_limits()
        self._refresh_machine_queues()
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
            # Guarded like the boot above (_log_loop_failure). CancelledError is a
            # BaseException and still propagates.
            try:
                await self._tick_once(loop)
                now = _now()
                # global pause (D34): skip our own fires, but keep ADVANCING the fire
                # table — a skipped fire is gone, never made up (D237).
                is_paused = pause.paused(self.server)
                for slug, due in list(self.next_fires.items()):
                    if now < due:
                        continue
                    info = self.catalog.get(slug)
                    if info is None:
                        self.next_fires.pop(slug, None)
                        continue
                    self.next_fires[slug] = firetimes.next_fire(info.cfg, now) or due
                    if is_paused:
                        log.info("scheduling paused — skipped due fire of %r", slug)
                        pause_skip.routine_fire_dropped(
                            self.server, slug, getattr(info.cfg, "cron", "") or "",
                            due, self.next_fires[slug])
                        continue
                    await self.runner.fire(info.cfg, reason="schedule")
                # D71: due LANE fires — arm the sequential chain; LaneRunManager
                # (ticked below) fires member 0 and chains the rest on completion.
                for lane_id, due in list(self.lane_next_fires.items()):
                    if now < due:
                        continue
                    lane = next((x for x in self.scheduled_lanes if x["id"] == lane_id), None)
                    if lane is None:
                        self.lane_next_fires.pop(lane_id, None)
                        continue
                    self.lane_next_fires[lane_id] = (
                        firetimes.next_fire(lanes.schedulable(lane), now) or due)
                    if is_paused:
                        log.info("scheduling paused — skipped due lane fire of %r", lane_id)
                        # recorded in `pause_skip`, beside the routine path, so the two never drift
                        pause_skip.lane_fire_dropped(
                            self.server, lane, due, self.lane_next_fires[lane_id])
                        continue
                    rec = lane_runs_store.arm(
                        self.server.routines_home, lane,
                        default_on_failure=lanes.default_on_failure(
                            self.server.routines_home),
                        armed_by="schedule")
                    if rec is None:
                        # the chain overrun rule: a lane still mid-chain skips this
                        # fire (the routine analog is Runner.fire's overrun_skipped)
                        log.info("lane fire skipped — chain still in flight lane=%s", lane_id)
                        log_health_event(
                            self.server.routines_home, "lane_fire_refused",
                            routine=lane_id, run_id="",
                            detail="due scheduled lane fire skipped - previous chain "
                                   "still in flight (a wedged chain starves every later fire)")
                    else:
                        log.info("lane fire armed lane=%s members=%d", lane_id,
                                 len(rec.get("members") or []))
                firemiss.persist(self.server, self.next_fires, self.lane_next_fires)
                self._refresh_limits()
                self._refresh_machine_queues()
                # detached tasks — pause held per phase in the manager, not the guard below (F721)
                await self.detached.tick()
                # one-shots: a due request fires ONCE; one due while paused is SKIPPED (D237)
                await self.oneshots.tick(self.catalog, paused=is_paused)
                if not is_paused:
                    # event triggers: spooled webhook events → coalesced fires
                    await self.triggers.tick(self.catalog)
                    # sequential lane fires: advance each armed chain one member per tick
                    await self.lane_runs.tick(self.catalog)
                # Upkeep runs BESIDE the tick (`_off_tick`), never inside it: OAuth refreshes
                # expiring connections with a 20 s POST each, and the library watch re-resolves
                # every routine after a library change — awaited here, either held every fire
                # behind it.
                self._off_tick("oauth", self.oauth.tick)
                self._off_tick("library-watch", self.library.tick)
                self._off_tick("backup-watch", self.backup.tick)
                self._off_tick("marker-watch", self.markers.tick)
                self._off_tick("owed-watch", self.owed.tick)
                self._off_tick("item-record-watch", self.item_records.tick)
            except _TickSkip:
                continue  # draining / shutting down: fire nothing this tick
            except Exception as exc:
                self._log_loop_failure("tick", exc)

    def _off_tick(self, key: str, work: Callable[[], Coroutine[None, None, None]]) -> None:
        """Start `work` as a task beside the tick unless the previous one for `key` is still
        running. Every pass started here (the two refreshes below, OAuth upkeep, the library and
        endpoint watches) ends in a thread on the loop's default executor, and a provider or box
        that answers slowly holds its attempt for a whole connect timeout — awaited in the tick it
        held every fire behind it, and started afresh each 5 s tick it stacked threads on the pool
        every run's llm tailer awaits. The task is KEPT here: the loop holds only a weak reference
        to a task, so one nobody holds may be collected mid-flight.
        """
        running = self._off_tick_tasks.get(key)
        if running is not None and not running.done():
            return
        self._off_tick_tasks[key] = asyncio.create_task(work())

    def _refresh_machine_queues(self) -> None:
        """Mirror every EXCLUSIVE machine's job queue (rsched/machines/jobqueue.py) so the
        prompt and the console can read it without an SSH round-trip per reader. Off the tick in a
        thread and never fatal: a GPU box being down must not stop the scheduler, and a stale mirror
        reads as UNKNOWN rather than as a free machine — which is the one failure mode that would
        cause the collision this mechanism exists to prevent.

        Noticing every 5s is not the same as READING every 5s, and the two were once the same
        call: the TTL is jobqueue's (REFRESH_AFTER_S), and ONE refresh runs at a time
        (`_off_tick`). An unreachable box holds each attempt for its connect timeout (20-60s), so
        a fresh attempt per tick stacked up to a dozen threads on the loop's default executor (8
        workers on the 4-core host) — the pool LibraryWatch, OAuth and every llm tailer draw from.
        """
        from rsched.machines.jobqueue import refresh as refresh_queues

        if not any(m.exclusive for m in (self.server.machines or {}).values()):
            return

        async def go() -> None:
            try:
                await asyncio.to_thread(refresh_queues, self.server)
            except Exception as exc:
                log.warning("machine queue refresh failed: %s", exc)

        self._off_tick("machine-queues", go)

    def _refresh_limits(self) -> None:
        """Re-ask each provider what its models' real limits are, behind a 24h TTL
        (endpoints/catalog/limits.py). Off the tick's critical path in a thread, and never fatal:
        this is a convenience that replaces hand-entered guesses, so a provider being down means the
        previous figures stand.

        Reading provider METADATA is not an outbound message, so the 0.230.0 ban on
        engine/daemon-implicit sends does not reach it — nothing is told anything, and the result
        is derived state under `.control/`, never config. The cache stays stale until a refresh
        WRITES it, and asking every provider in turn can take several connect timeouts — so
        without `_off_tick` every tick in between started another full refresh beside the one
        still running.
        """
        from rsched.endpoints.catalog import limits

        if not limits.stale(self.server):
            return

        async def go() -> None:
            try:
                out = await asyncio.to_thread(limits.refresh, self.server)
                log.info("model limits refreshed: %d known, %d not listed by their provider",
                         out["written"], len(out["misses"]))
            except Exception as exc:
                log.warning("model limits refresh failed: %s", exc)

        self._off_tick("model-limits", go)

    async def _tick_once(self, loop) -> None:
        """The tick preamble: restart state machine, then a due registry rescan. Raises
        _TickSkip when the restart machine says to fire nothing this tick.
        """
        if self._maybe_restart():
            raise _TickSkip
        if loop.time() - self._last_scan >= self.server.registry_rescan_s:
            await asyncio.to_thread(self.rescan)
            self._last_scan = loop.time()

    def _maybe_restart(self) -> bool:
        """Drive the graceful self-restart state machine. Returns True only when the scheduler
        should fire nothing this tick — i.e. it is shutting down. A pending restart NEVER blocks
        starting a run or conversation while it waits (operator, 2026-09-03): it keeps scheduling
        normally and fires only once the system has been idle for restart.RESTART_IDLE_S.
        """
        if self._shutting_down:
            return True
        requested = restart.restart_requested(self.server)
        active = self.runner.active_states()
        # How long nothing has been active — the quiet gap a pending restart waits for.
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
            return False   # keep firing: a pending restart never blocks a start
        # action == "restart": idle long enough — shut down so the supervisor relaunches new code
        self.runner.draining = True   # refuse a fire racing the SIGTERM window
        self._shutting_down = True
        restart.clear_request(self.server)
        # F480: leave the breadcrumb BEFORE the signal — the next boot's orphan reap reads it
        # to tell this deliberate restart from a crash, and after SIGTERM there is no later
        # moment in which to write it.
        restart.trigger_shutdown(self.server)
        return True

    def snapshot(self) -> dict:
        """For /api/status and the dashboard. The live-run maps are the runner's."""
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
        }
