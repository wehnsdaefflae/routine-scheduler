"""OneShotManager — turns spooled one-shot requests into a single routine fire.

The web layer / the `schedule_run` engine action arm a one-shot durably
(rsched.scheduling.schedule_once → the `.control/schedule-once/<slug>/` request spool); this
manager, ticked from the scheduler beside TriggerManager after the cron-fire loop, is the ONLY thing
that turns a due request into a run — so run spawning, one-run-per-routine, max_concurrent_runs and
the restart drain stay the daemon's job, exactly as for cron and trigger fires.

AUTO-DEACTIVATE = CONSUME: on a successful fire the manager DELETES the request file. The
armed file is gone, so nothing can re-fire it — that IS the non-repeating guarantee (no
routine.yaml rewrite, no self-disabling cron).

A MISSED one-shot is SKIPPED, like a missed cron fire (D237, operator 2026-11-05: "yes, skip
missed one-shots too"). Missed means nobody was there to fire it: its `fire_at` fell before this
daemon process started (the daemon was down), or it came due while scheduling was PAUSED. Either
way the request is consumed unfired and `oneshot_skipped` names it, with `reason`. A request
that is merely WAITING — its routine still running, the daemon draining — is not missed: it
fires as soon as the routine is free, as before.

Delivery is crash-safe: the reason is written as a DETERMINISTIC inbox message
(msg-once-<id>.json) before the request is consumed, so a crash between injection and unlink
re-delivers the same file; a crash between injection and fire leaves the message durable in
the inbox — the routine's next run drains it. All state lives on disk; a tick is idempotent
and needs no boot reconcile. Full spec: docs/schedule-once.md.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core import spool
from rsched.core.ids import now_iso
from rsched.daemon.runner import Runner
from rsched.daemon.tickguard import ItemGuard, PassGuard
from rsched.health.health_events import log_health_event
from rsched.messages import inbox as inbox_mod
from rsched.runs import registry
from rsched.scheduling import schedule_once, scheduleproj

log = logging.getLogger("rsched.scheduling.schedule_once")


def _parse(value: object) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value))
    except (ValueError, TypeError):
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


class OneShotManager:
    """Owns the request-spool→fire side of one-shot triggers; constructed with the shared
    server + runner and ticked by the Scheduler with its live catalog.
    """

    def __init__(self, server: ServerConfig, runner: Runner):
        self.server = server
        self.runner = runner
        self.home = server.routines_home
        self.guard = ItemGuard(self.home, "one-shot manager")
        self.pass_guard = PassGuard(self.home, "one-shot manager")
        # A request due BEFORE this process started was due while the daemon was down.
        self.booted = datetime.now(UTC)

    async def tick(self, catalog: dict[str, registry.RoutineInfo], *,
                   paused: bool = False) -> None:
        """One pass over the spool. Never raises into the scheduler loop. `conv--<slug>`
        entries (a conversation's self-armed one-shots — engine/admin_handlers.handle_schedule_run
        namespaces them so a same-named routine can never be mis-fired) resolve to
        conversations_home and wake the conversation by RESUME, like a detached delivery.
        """
        with self.pass_guard.tick():            # a pass that dies before any request is filed
            for slug in schedule_once.slugs_with_requests(self.home):
                with self.guard.item(slug):     # one bad request never starves the rest
                    self._skip_missed(slug, paused=paused)
                    if paused:
                        continue
                    if slug.startswith("conv--"):
                        await self._service_conversation(slug)
                    else:
                        await self._service(slug, catalog.get(slug))

    def _skip_missed(self, slug: str, *, paused: bool) -> None:
        """Consume, unfired, every request nobody was there to fire (D237): due before this
        process started, or due now while scheduling is paused.
        """
        now = datetime.now(UTC)
        for path in schedule_once.pending_requests(self.home, slug):
            rec = schedule_once.read_request(path) or {}
            fire_at = _parse(rec.get("fire_at"))
            if fire_at is None:
                continue                        # _due_request drops the unreadable ones
            if fire_at < self.booted:
                why = "the daemon was down at its fire time"
            elif paused and fire_at <= now:
                why = "scheduling was paused at its fire time"
            else:
                continue
            spool.drop([path], what="schedule-once requests", slug=slug, reason=why)
            log_health_event(self.home, "oneshot_skipped", routine=slug, run_id="",
                             detail=f"one-shot {rec.get('id')} due {rec.get('fire_at')} was "
                                    f"skipped, not made up: {why} (D237)",
                             reason="down" if fire_at < self.booted else "paused",
                             fire_at=str(rec.get("fire_at") or ""))
            # D152 gap 5: the same fact on the hook stream, so a fold over `schedule`-triggered
            # hooks shows what became of each one instead of only what is still armed.
            scheduleproj.record_event(self.home, hook_id=str(rec.get("id") or ""),
                                      event="skipped", detail=why)

    def _due_request(self, slug: str, paths: list[Path]) -> tuple[Path, dict] | None:
        """The earliest-due armed request, dropping corrupt files as it goes (an unreadable
        request would otherwise be rescanned every 5s forever).
        """
        now = datetime.now(UTC)
        due: list[tuple[Path, dict, datetime]] = []
        for path in paths:
            rec = schedule_once.read_request(path)
            if not rec:
                spool.drop([path], what="schedule-once requests", slug=slug,
                           reason="unreadable request file")
                continue
            fire_at = _parse(rec.get("fire_at"))
            if fire_at is None:
                spool.drop([path], what="schedule-once requests", slug=slug,
                           reason="unreadable fire_at")
                continue
            if fire_at <= now:
                due.append((path, rec, fire_at))
        if not due:
            return None
        due.sort(key=lambda d: d[2])
        return due[0][0], due[0][1]

    async def _service(self, slug: str, info: registry.RoutineInfo | None) -> None:
        paths = schedule_once.pending_requests(self.home, slug)
        if not paths:
            return
        if info is None or not info.fireable:
            spool.drop(paths, what="schedule-once requests", slug=slug,
                           reason="routine missing, switched off or retired")
            return
        # one-run-per-routine: fire the EARLIEST-due request; any others fire on later ticks
        # once the routine is free again (the one-shot analog of trigger coalescing).
        first = self._due_request(slug, paths)
        if first is None or self.runner.draining or self.runner.is_active("routines", slug):
            return
        await self._fire(slug, info.cfg, first[0], first[1], resume_ts=None)

    async def _service_conversation(self, spool_slug: str) -> None:
        paths = schedule_once.pending_requests(self.home, spool_slug)
        if not paths:
            return
        from rsched.config import load_routine

        conv_dir = self.server.conversations_home / spool_slug.removeprefix("conv--")
        cfg = load_routine(conv_dir)[0] if (conv_dir / "routine.yaml").is_file() else None
        if cfg is None:
            spool.drop(paths, what="schedule-once requests", slug=spool_slug,
                           reason="conversation missing")
            return
        first = self._due_request(spool_slug, paths)
        if first is None or self.runner.draining or self.runner.is_active(
                "conversations", cfg.slug):
            return
        # a conversation continues its ONE run in place (finish-per-reply): wake it by
        # resuming the latest run; a conversation with no run yet fires fresh
        runs = sorted((conv_dir / "runs").iterdir()) if (conv_dir / "runs").is_dir() else []
        await self._fire(spool_slug, cfg, first[0], first[1],
                         resume_ts=runs[-1].name if runs else None)

    async def _fire(self, slug: str, cfg, path: Path, rec: dict,
                    *, resume_ts: str | None) -> None:
        # Inject-then-fire with no await between the is_active gate and runner.fire's own
        # re-check: one event loop, so nothing can slip a competing run in between.
        inbox_mod.file_message(cfg.dir, _fire_text(rec), via="schedule_once",
                               name=f"once-{rec.get('id')}")
        if resume_ts:
            rid = await self.runner.resume(cfg, resume_ts, reason="schedule_once")
        else:
            rid = await self.runner.fire(cfg, reason="schedule_once")
        # auto-deactivate = consume: the armed file is gone, nothing can re-fire it
        path.unlink(missing_ok=True)
        now = now_iso()
        state = schedule_once.read_state(self.home, slug)
        state.update(last_fired=now, fires=int(state.get("fires") or 0) + 1)
        schedule_once.write_state(self.home, slug, state)
        # D152 gap 5: the fire as a later fact about the SAME hook id, carrying the run id —
        # the one thing only this moment knows, and what makes "did this one-shot's run
        # happen?" answerable from the stream alone.
        scheduleproj.record_event(self.home, hook_id=str(rec.get("id") or ""), event="fired",
                                  detail=f"fired {slug} as {rid}" if rid
                                  else f"fire of {slug} was refused; the reason is in its inbox")
        if rid:
            log.info("schedule-once fired routine=%s run=%s req=%s", slug, rid, rec.get("id"))
        else:
            log.error("schedule-once fire refused routine=%s req=%s — reason already injected "
                      "as an inbox message; the next run picks it up", slug, rec.get("id"))

def _fire_text(rec: dict) -> str:
    """The injected user-message text: a one-line provenance head + the arming reason."""
    head = (f"[scheduled-once fire] armed by {rec.get('requested_by') or 'unknown'} "
            f"({rec.get('created')})")
    reason = str(rec.get("reason") or "").strip()
    return f"{head}:\n\n{reason}" if reason else f"{head}."
