"""Armed one-shots become single fires: the one consumer of the `.control/schedule-once/` spool.

A request is CONSUMED by its fire, and that deletion is the whole never-repeats guarantee. One
nobody was there to fire — due while the daemon was down, or while scheduling was paused — is
skipped like a missed cron fire: consumed unfired, and recorded. One WAITING for a busy routine
fires later; one still waiting when a drain ends in a restart was due before the new daemon came
up, so it is skipped too. The inbox message has a deterministic name and precedes the
deletion, so a crash in between re-delivers the same file. Semantics: docs/schedule-once.md.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

from rsched.config import RoutineConfig, ServerConfig, load_routine
from rsched.core import spool
from rsched.core.ids import now_iso
from rsched.daemon.runner import Runner
from rsched.daemon.tickguard import ItemGuard, PassGuard
from rsched.health.log import log_health_event
from rsched.messages import inbox
from rsched.runs import registry
from rsched.scheduling import schedule_once, scheduleproj

log = logging.getLogger("rsched.daemon.managers.schedule_once")

#: How a conversation's self-armed one-shot is spooled (`engine/actions/outbound` writes
#: it), so a routine of the same name is never fired for it.
_CONVERSATION_PREFIX = "conv--"


class _Due(NamedTuple):
    """One armed request whose moment has come."""

    path: Path
    record: dict
    fire_at: datetime


class OneShotManager:
    """Owns the request-spool→fire side of one-shots; constructed with the shared server + runner
    and ticked by the Scheduler with its live catalog.
    """

    def __init__(self, server: ServerConfig, runner: Runner):
        self.server = server
        self.runner = runner
        self.home = server.routines_home
        self.guard = ItemGuard(self.home, "one-shot manager")
        self.pass_guard = PassGuard(self.home, "one-shot manager")
        self.booted = datetime.now(UTC)   # a request due before this was due with nobody here

    async def tick(self, catalog: dict[str, registry.RoutineInfo], *,
                   paused: bool = False) -> None:
        """One pass over the spool. Never raises into the scheduler loop, and one bad request
        never starves the rest.
        """
        with self.pass_guard.tick():
            for slug in schedule_once.slugs_with_requests(self.home):
                with self.guard.item(slug):
                    self._skip_missed(slug, paused=paused)
                    if paused:
                        continue
                    if slug.startswith(_CONVERSATION_PREFIX):
                        await self._service_conversation(slug)
                    else:
                        await self._service(slug, catalog.get(slug))

    def _skip_missed(self, slug: str, *, paused: bool) -> None:
        """Consume, unfired, every request nobody was there to fire. An unreadable one is left to
        `_earliest_due`, which drops it.
        """
        now = datetime.now(UTC)
        for path in schedule_once.pending_requests(self.home, slug):
            record = schedule_once.read_request(path)
            fire_at = _utc(record.get("fire_at"))
            if fire_at is None:
                continue
            if fire_at < self.booted:
                reason, why = "down", "the daemon was down at its fire time"
            elif paused and fire_at <= now:
                reason, why = "paused", "scheduling was paused at its fire time"
            else:
                continue
            self._drop(slug, [path], why)
            log_health_event(self.home, "oneshot_skipped", routine=slug, run_id="",
                             detail=f"one-shot {record.get('id')} due {record.get('fire_at')} was "
                                    f"skipped, not made up: {why}",
                             reason=reason, fire_at=str(record.get("fire_at") or ""))

    async def _service(self, slug: str, info: registry.RoutineInfo | None) -> None:
        """Fire a routine for its earliest due request; any others wait for later ticks."""
        if info is None or not info.fireable:
            self._drop_all(slug, "routine missing, switched off or retired")
            return
        due = self._earliest_due(slug)
        if due is None or self.runner.draining or self.runner.is_active("routines", slug):
            return
        await self._fire(slug, info.cfg, due)

    async def _service_conversation(self, spool_slug: str) -> None:
        """Wake a conversation for its earliest due request. It continues its ONE run in place, so
        the wake RESUMES the latest run; a conversation that has none yet is fired.
        """
        conv_dir = self.server.conversations_home / spool_slug.removeprefix(_CONVERSATION_PREFIX)
        cfg = load_routine(conv_dir)[0] if (conv_dir / "routine.yaml").is_file() else None
        if cfg is None:
            self._drop_all(spool_slug, "conversation missing")
            return
        due = self._earliest_due(spool_slug)
        if due is None or self.runner.draining or self.runner.is_active(
                "conversations", cfg.slug):
            return
        last = registry.newest_run(conv_dir, cfg.slug)
        await self._fire(spool_slug, cfg, due, resume_ts=last.ts if last else None)

    def _drop_all(self, slug: str, reason: str) -> None:
        self._drop(slug, schedule_once.pending_requests(self.home, slug), reason)

    def _drop(self, slug: str, paths: list[Path], reason: str) -> None:
        """Consume requests that cannot fire, each with its ending on the hook stream: a row
        nothing ends reads as still armed there.
        """
        if paths:
            spool.drop(paths, what="schedule-once requests", slug=slug, reason=reason)
        for path in paths:
            scheduleproj.record_event(self.home, hook_id=schedule_once.request_id(path),
                                      event="skipped", detail=reason)

    def _earliest_due(self, slug: str) -> _Due | None:
        """The due request with the earliest `fire_at`, dropping unreadable ones on the way: left
        in place, each would be rescanned every tick forever.
        """
        now = datetime.now(UTC)
        due: list[_Due] = []
        for path in schedule_once.pending_requests(self.home, slug):
            record = schedule_once.read_request(path)
            fire_at = _utc(record.get("fire_at"))
            if fire_at is None:
                self._drop(slug, [path],
                           "unreadable fire_at" if record else "unreadable request file")
            elif fire_at <= now:
                due.append(_Due(path, record, fire_at))
        return min(due, key=lambda d: d.fire_at, default=None)

    async def _fire(self, slug: str, cfg: RoutineConfig, due: _Due,
                    *, resume_ts: str | None = None) -> None:
        # No await between the caller's is_active gate and the runner's own re-check: nothing can
        # slip a competing run in between the message and the run that reads it.
        record = due.record
        inbox.file_message(cfg.dir, _fire_text(record), via="schedule_once",
                           name=f"once-{record.get('id')}")
        refused = unexplained = "it could not be started"
        if resume_ts:
            rid = await self.runner.resume(cfg, resume_ts, reason="schedule_once")
            if not rid:
                refused = self.runner.resume_blocker(cfg, resume_ts) or unexplained
        else:
            rid = await self.runner.fire(cfg, reason="schedule_once")
            if not rid and (blocker := self.runner.fire_blocker(cfg)):
                refused = blocker[1]
        due.path.unlink(missing_ok=True)
        state = schedule_once.read_state(self.home, slug)
        state.update(last_fired=now_iso(), fires=int(state.get("fires") or 0) + 1)
        schedule_once.write_state(self.home, slug, state)
        # A later fact about the SAME hook id. It carries the run id, which only this moment
        # knows, so "did this one-shot's run happen?" is answerable from the stream alone.
        scheduleproj.record_event(self.home, hook_id=str(record.get("id") or ""), event="fired",
                                  detail=f"fired {slug} as {rid}" if rid
                                  else f"fire of {slug} was refused: {refused}")
        if rid:
            log.info("schedule-once fired routine=%s run=%s req=%s", slug, rid, record.get("id"))
        else:
            log.error("schedule-once fire refused routine=%s req=%s: %s — its message stays in the "
                      "inbox for the next run", slug, record.get("id"), refused)


def _utc(value: object) -> datetime | None:
    """A request's `fire_at` as a UTC instant, or None. A naive one is read as UTC, the way
    `schedule_once.parse_fire_at` reads it when the request is armed.
    """
    try:
        when = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)


def _fire_text(record: dict) -> str:
    """The injected message: a one-line provenance head and the reason it was armed with."""
    head = (f"[scheduled-once fire] armed by {record.get('requested_by') or 'unknown'} "
            f"({record.get('created')})")
    reason = str(record.get("reason") or "").strip()
    return f"{head}:\n\n{reason}" if reason else f"{head}."
