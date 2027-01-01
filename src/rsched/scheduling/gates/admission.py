"""Admission of an automatic fire: whether it becomes a run, and the record of that decision.

Only a scheduled or lane fire of a routine whose gate is enabled is judged; a resume, any
other fire reason, a conversation and a background task bypass. The fire is skipped only when
every check and the routine's own script answered "no work" and no inbox freight arrived
meanwhile, all inside ONE deadline. A gate that could not ESTABLISH an answer has not answered
"do not run": the fire is admitted, and `fire_gate_failed` records that nothing judged it.
Every decision of an enabled gate is written to the run's `gate.json`.
"""

from __future__ import annotations

import asyncio
import time

from rsched.config import RoutineConfig, ServerConfig
from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write, atomic_write_json, read_json
from rsched.health.log import log_health_event

from . import GateError
from .child import GatedRun, aborted, ask, check_abort, deadline_error

#: The fire reasons a gate judges. Every other one is somebody's explicit decision to run.
_GATED_REASONS = frozenset({"schedule", "lane"})


def terminal(run: GatedRun, state: str, outcome: str, detail: str) -> None:
    """Close out a run no engine will: write its terminal `status.json`, keeping what an
    earlier leg recorded there, and `result.md`.
    """
    raw = read_json(run.run_dir / "status.json", {})
    status = raw if isinstance(raw, dict) else {"run_id": run.run_id}
    status.update(
        state=state,
        outcome=outcome,
        summary=detail,
        updated=now_iso(),
        question=None,
    )
    atomic_write_json(run.run_dir / "status.json", status)
    atomic_write(run.run_dir / "result.md", detail + "\n")


def _log_gate_exit(run: GatedRun, cfg: RoutineConfig, server: ServerConfig, event: str,
                   detail: str, *, cause: str | None) -> None:
    """Put a gate failure in the health stream, where every other dead run already is.

    A gate that ENDED the run starts no engine, so no engine files `run_failed` and the reap
    sees a state that is already terminal. `fire_gate_failed` is the opposite case — the fire
    was ADMITTED — and the clause says which, because a reader of the stream sees only this
    sentence.
    """
    clause = (" - the gate could not answer, so the fire was ADMITTED and never judged"
              if event == "fire_gate_failed" else
              " - the admission gate ended the run before turn 0, so no engine ever started")
    log_health_event(server.routines_home, event, routine=cfg.slug, run_id=run.run_id,
                     detail=detail + clause, cause=cause)


async def decide(run: GatedRun, cfg: RoutineConfig, server: ServerConfig, reason: str,
                 meta: dict) -> dict:
    """Ask the declarative checks, then the routine's own script, and merge their answers into
    `meta` (what gate.json records). Work from either is a run; a skip needs both to agree.

    The checks' fingerprints are recorded whatever the decision: an ADMITTED run's gate.json
    is the baseline the next fire compares against — except where this fire was admitted BEFORE
    any check was asked (a built-in reason), which records none, and `baseline` then carries
    the prints of the last fire that did ask. Whose checks were asked is the kit's
    `source`, recorded as is; a gate the last run wrote REPLACES the routine's checks, its
    script among them, so the script is not asked behind it.
    """
    checks = cfg.run_gate.checks
    declarative = [c for c in checks if c.get("kind") != "script"]
    wants_script = any(c.get("kind") == "script" for c in checks)
    decisions: list[dict] = []
    if declarative:
        res = await ask(run, cfg, server, reason, "checks")
        meta["checks"] = res.get("checks") or []
        prints = {r["id"]: r["fingerprint"] for r in meta["checks"] if r.get("fingerprint")}
        if prints:
            meta["fingerprints"] = prints
        if isinstance(res.get("source"), dict):
            meta["source"] = res["source"]
        decisions.append(res)
    run_written = meta.get("source", {}).get("kind") == "run"
    if wants_script and not run_written and not (
            decisions and decisions[-1]["decision"] == "run"):
        started = time.perf_counter()
        res = await ask(run, cfg, server, reason, "script")
        # The kit times its own checks; the predicate's row is built here, so its share of the
        # deadline is measured here or nowhere.
        meta.setdefault("checks", []).append(
            {"id": "script", "kind": "script", "work": res["decision"] == "run",
             "reason": res["reason"][:300],
             "elapsed_s": round(time.perf_counter() - started, 3)})
        decisions.append(res)
    if not decisions:
        raise GateError("the gate is enabled but lists no checks")
    run_answers = [d for d in decisions if d["decision"] == "run"]
    chosen = run_answers[0] if run_answers else {
        "decision": "skip", "reason": " · ".join(d["reason"] for d in decisions)[:1000]}
    meta.update(decision=chosen["decision"], reason=chosen["reason"])
    return {"version": 1, "decision": chosen["decision"], "reason": chosen["reason"]}


async def _skip_reason(run: GatedRun, cfg: RoutineConfig, server: ServerConfig, reason: str,
                       meta: dict) -> str | None:
    """Why this fire is skipped, or None when it is admitted — under ONE deadline across
    preparation, every predicate and the inbox race guard.
    """
    try:
        async with asyncio.timeout(cfg.run_gate.timeout_s):
            result = await decide(run, cfg, server, reason, meta)
            check_abort(run)
            if result["decision"] == "run":
                return None
            inbox = await ask(run, cfg, server, reason, "inbox")
            check_abort(run)
            if inbox["decision"] == "run":
                meta.update(decision="bypass", reason="inbox arrived during gate")
                return None
    except TimeoutError:
        raise deadline_error(cfg.run_gate.timeout_s) from None
    return str(result["reason"])


async def admit(run: GatedRun, cfg: RoutineConfig, server: ServerConfig, reason: str,
                resume: bool) -> bool:
    """True when the fire may become a run: no gate, a bypass, an explicit admission, or a
    gate that failed to answer. False when it was skipped or aborted, its run closed out here.
    """
    if aborted(run):
        return False
    if not cfg.run_gate.enabled:
        return True
    meta: dict = {"version": 1, "fire_reason": reason, "run_id": run.run_id}
    try:
        bypass = (
            "resume"
            if resume
            else "scope"
            if reason not in _GATED_REASONS or cfg.kind or run.background
            else ""
        )
        if bypass:
            meta.update(decision="bypass", reason=bypass)
            return True
        skipped = await _skip_reason(run, cfg, server, reason, meta)
        if skipped is None:
            return True
        terminal(run, "finished", "skipped", "Run gate skipped: " + skipped)
        return False
    except asyncio.CancelledError:
        terminal(run, "aborted", "failed", "Run gate cancelled")
        meta.update(decision="error", reason="cancelled")
        _log_gate_exit(run, cfg, server, "run_canceled", "Run gate cancelled",
                       cause="user_abort" if run.user_cancel else "unknown")
        raise
    except Exception as exc:
        detail = "Run gate failed: " + str(exc)[:1000]
        meta.update(decision="error", reason=detail)
        if aborted(run):
            terminal(run, "aborted", "failed", detail)
            _log_gate_exit(run, cfg, server, "run_canceled", detail, cause="user_abort")
            return False
        # The fire is ADMITTED: an unestablished answer counts as work. `decision: error`
        # still stands in gate.json, so a reader counts this fire as judged by nothing.
        # `event=` is a KEYWORD because the health vocabulary's checker finds event names in
        # the literals at a `log_health_event` call and in `event=` keywords only.
        _log_gate_exit(run, cfg, server, event="fire_gate_failed", detail=detail, cause=None)
        return True
    finally:
        # A resumed run is the same run its gate already admitted: that record is kept, never
        # replaced by "resume".
        if meta.get("reason") != "resume" or not (run.run_dir / "gate.json").exists():
            atomic_write_json(run.run_dir / "gate.json", meta)
