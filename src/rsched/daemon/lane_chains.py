"""Advancing an armed lane chain: a lane's members fired back to back, each once and in order.

`fleet/lane_runs` keeps a chain's state on disk; `LaneRunManager` is the only thing that turns it
into runs. A member runs for minutes and a tick is seconds, so each tick makes at most ONE
transition per lane — wait for the member in flight, record its ending, or fire the next — and a
restart resumes wherever the file stands.

A member fails the chain's `on_failure` policy when its outcome is anything but `ok`, or when it
crashed or names no routine at all, so a broken member never hangs the chain. A member switched
off or retired is skipped on purpose and fails nothing.
"""

from __future__ import annotations

import logging

from rsched.config import ServerConfig
from rsched.core.ids import now_iso
from rsched.core.paths import read_json
from rsched.fleet import lane_runs
from rsched.fleet.lanes import member_slugs
from rsched.health.log import log_health_event
from rsched.runs import registry

from . import restart
from .engine_process import pid_alive
from .runner import Runner
from .tickguard import ItemGuard, PassGuard

log = logging.getLogger("rsched.daemon.lane_chains")

#: The outcomes that fail nothing: the member did its job, or was deliberately off.
_NOT_A_FAILURE = ("ok", "skipped")


class LaneRunManager:
    """Owns the advance side of armed chains; constructed with the shared server + runner and
    ticked by the Scheduler with its live catalog.
    """

    def __init__(self, server: ServerConfig, runner: Runner):
        self.server = server
        self.runner = runner
        self.home = server.routines_home
        self.guard = ItemGuard(self.home, "lane-run manager")
        self.pass_guard = PassGuard(self.home, "lane-run manager")

    async def tick(self, catalog: dict[str, registry.RoutineInfo]) -> None:
        """One pass over every chain in flight. Never raises into the scheduler loop, and one
        chain that raises never stalls the others.
        """
        with self.pass_guard.tick():
            for rec in lane_runs.in_flight(self.home):
                with self.guard.item(str(rec.get("lane_id") or rec.get("id") or "?")):
                    await self._advance(rec, catalog)

    async def _advance(self, rec: dict, catalog: dict[str, registry.RoutineInfo]) -> None:
        if rec.get("current_run"):
            self._collect(rec, catalog)
        else:
            await self._fire_next(rec, catalog)

    def _finalize(self, rec: dict, status: str) -> None:
        """End the chain (`done` or `stopped`): file it, then consume the in-flight file, which
        frees the lane to be armed again.

        The event is the chain's only durable record, and a scheduled lane's heartbeat: its
        absence over a schedule period is how a starved lane shows. `stopped_by` names the last
        failed member's RUN, so a later correction of that run can be matched to this row.
        """
        lane_id = str(rec.get("lane_id") or "")
        rec["status"] = status
        rec["ended"] = now_iso()
        entries = rec.get("log") or []
        stopped_by = next((str(e.get("run_id")) for e in reversed(entries)
                           if e.get("outcome") not in _NOT_A_FAILURE and e.get("run_id")), "")
        log_health_event(
            self.home, f"lane_chain_{status}", routine=lane_id,
            run_id=str(rec.get("id") or ""),
            stopped_by=stopped_by or None,
            detail=chain_detail(rec, entries))
        log.info("lane chain %s lane=%s members=%d", status, lane_id,
                 len(rec.get("members") or []))
        lane_runs.remove(self.home, lane_id)

    def _collect(self, rec: dict, catalog: dict[str, registry.RoutineInfo]) -> None:
        """Record the member in flight once it has ended and apply the failure policy. The next
        fire is a later tick's.
        """
        result = self._member_result(rec, catalog)
        if result is None:
            return
        state, outcome = result
        slug = str(rec["current_run"]).partition(":")[0]
        _record_member(rec, slug, state=state, outcome=outcome, run_id=rec["current_run"])
        if outcome not in _NOT_A_FAILURE and rec.get("on_failure") == "stop":
            self._finalize(rec, "stopped")
        elif rec["cursor"] >= len(member_slugs(rec)):
            self._finalize(rec, "done")
        else:
            lane_runs.save(self.home, rec)

    async def _fire_next(self, rec: dict, catalog: dict[str, registry.RoutineInfo]) -> None:
        """Fire the member at the cursor, pass over one that cannot run, or end the chain once
        the cursor has passed the last. A member already running, or a fire the runner refuses,
        is tried again next tick.
        """
        lane_id = str(rec.get("lane_id") or "")
        fire_list = member_slugs(rec)
        cursor = int(rec.get("cursor") or 0)
        if cursor >= len(fire_list):
            self._finalize(rec, "done")
            return
        if self.runner.draining:
            return
        slug = fire_list[cursor]
        if restart.restart_requested(self.server) and not self.runner.active:
            # The gap between two members is shorter than the idle window a restart waits for, so
            # back-to-back chains would hold a pending one off for hours. The member fires on the
            # new code at the first tick after the boot.
            log.info("lane member held for a pending restart lane=%s slug=%s", lane_id, slug)
            return
        info = catalog.get(slug)
        if info is None:
            self._pass_over_missing(rec, lane_id, slug)
            return
        if not info.cfg.enabled or info.retired:
            why = "retired (finish line reached)" if info.retired else "switched off"
            _record_member(rec, slug, state="skipped", outcome="skipped")
            log.info("lane member skipped lane=%s slug=%s (%s)", lane_id, slug, why)
            lane_runs.save(self.home, rec)
            return
        if self.runner.is_active("routines", slug):
            return
        rid = await self.runner.fire(info.cfg, reason="lane")
        if rid:
            rec["current_run"] = rid
            rec["status"] = "running"
            lane_runs.save(self.home, rec)
            log.info("lane fired member lane=%s slug=%s run=%s (%d/%d)",
                     lane_id, slug, rid, cursor + 1, len(fire_list))

    def _pass_over_missing(self, rec: dict, lane_id: str, slug: str) -> None:
        """Record a member that is no routine in any home as a failure, and apply the policy."""
        stops = rec.get("on_failure") == "stop"
        _record_member(rec, slug, state="skipped", outcome="failed")
        log.warning("lane member missing lane=%s slug=%s", lane_id, slug)
        log_health_event(
            self.home, "lane_chain_member_skipped", routine=slug, run_id="",
            detail=f"lane {rec.get('name') or lane_id} ({lane_id}): member is not a routine "
                   "in any home - "
                   + ("chain stops (on_failure=stop)" if stops else "chain continues"))
        if stops:
            self._finalize(rec, "stopped")
        else:
            lane_runs.save(self.home, rec)

    def _member_result(self, rec: dict,
                       catalog: dict[str, registry.RoutineInfo]) -> tuple[str, str] | None:
        """`(state, outcome)` once the member in flight has ended, else None. A run whose dir is
        gone, or whose pid is dead while nobody tracks it, crashed: it counts as failed.
        """
        run_id = str(rec.get("current_run") or "")
        slug, _, ts = run_id.partition(":")
        if not slug or not ts:
            return ("failed", "failed")
        info = catalog.get(slug)
        run_dir = (info.cfg.dir if info else self.home / slug) / "runs" / ts
        st = read_json(run_dir / "status.json")
        if not isinstance(st, dict):
            return None if self.runner.is_active("routines", slug) else ("failed", "failed")
        state = str(st.get("state") or "unknown")
        if state in registry.TERMINAL_STATES:
            outcome = st.get("outcome") or ("ok" if state == "finished" else state)
            return (state, str(outcome))
        if not self.runner.is_active("routines", slug) and not pid_alive(st.get("pid")):
            return ("failed", "failed")
        return None


def _record_member(rec: dict, slug: str, *, state: str, outcome: str,
                   run_id: str | None = None) -> None:
    """Log how the member at the cursor ended — `run_id` None when it never ran — and move on."""
    rec["log"].append({"slug": slug, "run_id": run_id, "state": state, "outcome": outcome})
    rec["current_run"] = None
    rec["cursor"] = int(rec.get("cursor") or 0) + 1


def chain_detail(rec: dict, entries: list[dict]) -> str:
    """The detail of a chain's closing event, in figures that add up: members = ran + skipped +
    missing + not reached.

    Counted against the members snapshotted at arm time. An entry without a run id is not a run,
    and a deliberate skip is not a not-ok.
    """
    lane_id = str(rec.get("lane_id") or "")
    members = len(member_slugs(rec))
    ran = sum(1 for e in entries if e.get("run_id"))
    skipped = [str(e.get("slug")) for e in entries if e.get("outcome") == "skipped"]
    not_ok = [str(e.get("slug")) for e in entries if e.get("outcome") not in _NOT_A_FAILURE]
    unreached = max(0, members - len(entries))
    parts = [f"{rec.get('name') or lane_id}: {ran} of {members} members ran"]
    if skipped:
        parts.append(f"{len(skipped)} skipped ({', '.join(skipped)})")
    parts.append(f"{len(not_ok)} not-ok" + (f" ({', '.join(not_ok)})" if not_ok else ""))
    if unreached:
        parts.append(f"{unreached} not reached")
    parts.append(f"armed_by={rec.get('armed_by') or '?'}, armed {rec.get('created')}")
    return ", ".join(parts)
