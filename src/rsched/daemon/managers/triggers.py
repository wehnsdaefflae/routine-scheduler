"""Spooled trigger events become routine fires: the one consumer of the `.control/triggers/` spool.

Events COALESCE: they wait while the routine has a run, the daemon drains for a restart or their
trigger cools down, and however many piled up the next fire is ONE run. Each still lands as its
own inbox message, so no payload is lost. The message gets a deterministic name and is written
before its event is unlinked, so a crash in between re-delivers the same file, and one before the
fire leaves it for the routine's next run. Semantics: docs/triggers.md.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core import spool
from rsched.core.ids import now_iso
from rsched.core.paths import read_json
from rsched.core.stamps import instant
from rsched.daemon.runner import Runner
from rsched.daemon.tickguard import ItemGuard, PassGuard
from rsched.messages import inbox
from rsched.runs import registry
from rsched.scheduling import triggers

log = logging.getLogger("rsched.daemon.managers.triggers")


class TriggerManager:
    """Owns the spool→fire side of event triggers; constructed with the shared server + runner
    and ticked by the Scheduler with its live catalog.
    """

    def __init__(self, server: ServerConfig, runner: Runner):
        self.runner = runner
        self.home = server.routines_home
        self.guard = ItemGuard(self.home, "trigger manager")
        self.pass_guard = PassGuard(self.home, "trigger manager")

    async def tick(self, catalog: dict[str, registry.RoutineInfo]) -> None:
        """One pass over the spool. Never raises into the scheduler loop, and one routine that
        raises never starves the rest.
        """
        with self.pass_guard.tick():
            for slug in triggers.slugs_with_events(self.home):
                with self.guard.item(slug):
                    await self._service(slug, catalog.get(slug))

    async def _service(self, slug: str, info: registry.RoutineInfo | None) -> None:
        """Fire one routine for the events that are ready; drop the ones nothing can act on."""
        paths = triggers.pending_events(self.home, slug)
        if not paths:
            return
        if info is None or not info.fireable:
            spool.drop(paths, what="trigger events", slug=slug,
                       reason="routine missing, switched off or retired")
            return
        cooldowns = {str(t["id"]): int(t.get("cooldown_s") or 0) for t in info.cfg.triggers
                     if t.get("type") == "webhook"}
        events: list[tuple[Path, dict]] = []
        stale: list[Path] = []
        for path in paths:
            event = read_json(path)
            if isinstance(event, dict) and str(event.get("trigger")) in cooldowns:
                events.append((path, event))
            else:
                stale.append(path)
        if stale:
            spool.drop(stale, what="trigger events", slug=slug,
                       reason="trigger deleted or event unreadable")
        if not events or self.runner.draining or self.runner.is_active("routines", slug):
            return
        # Cooldown is PER TRIGGER: an event of one still cooling waits while a sibling's fire.
        ledger = _per_trigger(triggers.read_state(self.home, slug))
        ready = [(path, event) for path, event in events
                 if not _cooling(ledger.get(str(event.get("trigger")), {}),
                                 cooldowns[str(event.get("trigger"))])]
        if ready:
            await self._fire(slug, info, ready)

    async def _fire(self, slug: str, info: registry.RoutineInfo,
                    events: list[tuple[Path, dict]]) -> None:
        # No await between the caller's is_active gate and runner.fire's own re-check: nothing can
        # slip a competing run in, so only THIS fire can drain these messages.
        for path, event in events:
            inbox.file_message(info.cfg.dir, _event_text(event), via="trigger",
                               name=f"trig-{path.stem}")
            path.unlink(missing_ok=True)
        rid = await self.runner.fire(info.cfg, reason="trigger")
        self._record_fire(slug, [str(event.get("trigger")) for _, event in events])
        if rid:
            log.info("trigger fired routine=%s run=%s events=%d", slug, rid, len(events))
        else:
            log.error("trigger fire refused routine=%s — %d event(s) already injected as "
                      "inbox messages; the next run picks them up", slug, len(events))

    def _record_fire(self, slug: str, trigger_ids: list[str]) -> None:
        """Count one fire in the routine's ledger, and each of its events against its trigger."""
        now = now_iso()
        state = triggers.read_state(self.home, slug)
        ledger = _per_trigger(state)
        for tid in trigger_ids:
            seen = int(ledger.get(tid, {}).get("events") or 0)
            ledger[tid] = {"last_fired": now, "events": seen + 1}
        state.update(last_fired=now, fires=int(state.get("fires") or 0) + 1, triggers=ledger)
        triggers.write_state(self.home, slug, state)


def _per_trigger(state: dict) -> dict[str, dict]:
    """The ledger's per-trigger counters, without any entry a hand edit left unreadable."""
    raw = state.get("triggers")
    if not isinstance(raw, dict):
        return {}
    return {tid: row for tid, row in raw.items() if isinstance(row, dict)}


def _cooling(counters: dict, cooldown_s: int) -> bool:
    """Is this trigger still inside the cooldown its last fire opened? One that never fired, or
    whose stamp names no moment, is not.
    """
    fired = instant(counters.get("last_fired"))
    if fired is None or cooldown_s <= 0:
        return False
    return (datetime.now(UTC) - fired).total_seconds() < cooldown_s


def _event_text(event: dict) -> str:
    """The injected message: a one-line provenance head and the verbatim payload."""
    head = f"[webhook event] trigger {event.get('trigger')} received {event.get('ts')}"
    if event.get("content_type"):
        head += f" ({event['content_type']})"
    payload = str(event.get("payload") or "").strip()
    return f"{head}:\n\n{payload or '(empty payload)'}"
