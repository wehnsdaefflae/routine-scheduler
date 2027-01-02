"""The daemon's upkeep: every refresh and watch that runs BESIDE the scheduler tick.

A provider or a box that answers slowly holds its pass for a whole connect timeout. Awaited in the
tick it would hold every fire behind it, and started afresh each tick it would fill the thread
pool the live runs' tailers share. So each pass is its own task, with one in flight per key.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING

from rsched.config import ServerConfig
from rsched.daemon.watches.backup import BackupWatch
from rsched.daemon.watches.data_held import DataWatch
from rsched.daemon.watches.item_records import ItemRecordWatch
from rsched.daemon.watches.library import LibraryWatch
from rsched.daemon.watches.migration_deadlines import MarkerWatch
from rsched.daemon.watches.owed import OwedWatch
from rsched.daemon.watches.scratch import ScratchWatch
from rsched.daemon.watches.stuck import StuckWatch
from rsched.endpoints.catalog import limits
from rsched.machines import jobqueue
from rsched.sandbox.machine import settings as machine_settings

from .oauth_refresh import OAuthRefreshManager

if TYPE_CHECKING:   # the scheduler owns this
    from .scheduler import Scheduler

log = logging.getLogger("rsched.daemon.upkeep")


class Upkeep:
    """The upkeep passes and the task each one is running in. `scheduler` is what the owed-work
    watch reads the fire tables and live runs from.
    """

    def __init__(self, server: ServerConfig, scheduler: Scheduler):
        self.server = server
        self.oauth = OAuthRefreshManager(server)
        self.library = LibraryWatch(server)
        self.backup = BackupWatch(server)
        self.markers = MarkerWatch(server)
        self.owed = OwedWatch(server, scheduler)
        self.item_records = ItemRecordWatch(server)
        self.stuck = StuckWatch(scheduler.runner)
        self.scratch = ScratchWatch(scheduler.runner)
        self.data = DataWatch(server)
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def start(self) -> None:
        """Start every pass that is due and not still running."""
        self._off_tick("machine-settings", self.publish_machine_settings)
        self.refresh_limits()
        self.refresh_machine_queues()
        self._off_tick("oauth", self.oauth.tick)
        self._off_tick("library-watch", self.library.tick)
        self._off_tick("backup-watch", self.backup.tick)
        self._off_tick("marker-watch", self.markers.tick)
        self._off_tick("owed-watch", self.owed.tick)
        self._off_tick("item-record-watch", self.item_records.tick)
        self._off_tick("stuck-watch", self.stuck.tick)
        self._off_tick("scratch-watch", self.scratch.tick)
        self._off_tick("data-watch", self.data.tick)

    def _off_tick(self, key: str, work: Callable[[], Coroutine[None, None, None]]) -> None:
        """Start `work` as a task unless the last one for `key` still runs. The task is kept: the
        loop holds only a weak reference, and one nobody holds may be collected mid-flight.
        """
        running = self._tasks.get(key)
        if running is None or running.done():
            self._tasks[key] = asyncio.create_task(work())

    async def publish_machine_settings(self) -> None:
        """Keep the virtual machine's settings as config.yaml has them: its broker grants nothing
        without them. Never fatal: the broker goes on refusing with its reason, and the next tick
        tries again.
        """
        try:
            if await asyncio.to_thread(machine_settings.publish, self.server):
                log.info("the virtual machine's settings were written")
        except OSError as exc:
            log.warning("the virtual machine's settings could not be written: %s", exc)

    def refresh_machine_queues(self) -> None:
        """Mirror every EXCLUSIVE machine's job queue, so its readers need no SSH round-trip.
        `jobqueue` keeps the interval. Never fatal: a stale mirror reads as UNKNOWN, never as a
        free machine.
        """
        if not any(m.exclusive for m in (self.server.machines or {}).values()):
            return

        async def go() -> None:
            try:
                await asyncio.to_thread(jobqueue.refresh, self.server)
            except Exception as exc:
                log.warning("machine queue refresh failed: %s", exc)

        self._off_tick("machine-queues", go)

    def refresh_limits(self) -> None:
        """Ask each provider again what its models' real limits are, once the cached answer is
        stale. Never fatal: when a provider is down, the previous figures stand.
        """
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
