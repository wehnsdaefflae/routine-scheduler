"""The escalation ladder's trigger: when a supervisory rung is due, running it, filing its answer.

The run doing the work is the worker; each supervisor is one rung up and runs as an ordinary
child. The worker is held while its rung runs and its turn counter does not move. Everything is
best-effort: a rung that fails or cannot start leaves the worker as it was and writes one
transcript event, because a run must never fail over its own supervision.
"""

from __future__ import annotations

import json
import logging

from rsched.config.base import DEFAULT_LADDER, DEFAULT_TURN_INTERVAL, MIN_OVERSIGHT_TURNS
from rsched.engine.children import child
from rsched.engine.loop import switches
from rsched.library.repo import workflows_dir
from rsched.messages import inbox

from . import directive, dispatch

log = logging.getLogger("rsched.engine.oversight.ladder")

DEFAULT_RUNG_HEIGHT = int(DEFAULT_LADDER["rung_height"])

#: The workflow pattern a rung runs on: a run whose output binds another run must be instructed
#: in supervision.
SUPERVISOR_WORKFLOW = "supervise-a-run"

#: The events that pull an escalation forward of its interval. Nothing in the engine raises any
#: of them yet, so until something does a rung comes from the interval or a person's request.
PULL_FORWARD = ("repeat_failure", "outcome_claimed_met", "worker_requested")

#: The longest a worker waits for its supervisor, in seconds: losing one directive is cheaper
#: than a wedged supervisor holding the run.
_MAX_WAIT_S = 900


def oversight_turns_for(interval: int) -> int:
    """A rung's own turn cap, derived from the interval it must read: a read term that grows at
    half the interval plus a fixed term to judge in, so a long interval is not starved and a rung
    stays cheaper than the work it judges.
    """
    return max(interval // 2 + 1, MIN_OVERSIGHT_TURNS)


def supervisor_pattern_missing(server) -> str:
    """Why the supervisor's workflow pattern does not resolve in the library; "" when it does.

    A child whose pattern is unknown degrades to the generic recipe. That would hand an
    uninstructed run authority over this one, so the rung is skipped instead.
    """
    home = server.libraries_home
    if home is None:
        return "no library home configured"
    try:
        found = (workflows_dir(home) / f"{SUPERVISOR_WORKFLOW}.py").is_file()
    except OSError as exc:
        return f"library unreadable ({exc})"
    return "" if found else f"workflow pattern {SUPERVISOR_WORKFLOW!r} is not in the library"


def ladder_settings(ctx) -> dict:
    """The ladder's knobs for this run: `enabled` and `rung_height` (the recursion limit) are the
    user's, `turn_interval` and the rung's own `oversight_turns` tuning's. Read at every turn
    boundary, so a malformed knob takes its default instead of ending the run.
    """
    cfg = getattr(ctx.routine, "ladder", None)
    tuning = getattr(ctx.routine, "tuning", None)
    cfg = cfg if isinstance(cfg, dict) else {}
    tuning = tuning if isinstance(tuning, dict) else {}
    interval = _positive(tuning.get("ladder_turn_interval"), DEFAULT_TURN_INTERVAL)
    turns = _positive(tuning.get("oversight_turns"), oversight_turns_for(interval))
    return {
        "enabled": bool(cfg.get("enabled", False)),
        "turn_interval": interval,
        "rung_height": _positive(cfg.get("rung_height"), DEFAULT_RUNG_HEIGHT),
        "oversight_turns": max(turns, MIN_OVERSIGHT_TURNS),
    }


def _positive(value: object, fallback: int) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 \
        else fallback


def pull_forward_reason(loop) -> str | None:
    """Which `PULL_FORWARD` event has fired since the last rung, or None."""
    repeat, claimed, requested = PULL_FORWARD
    if loop.ctx.escalation_requested:
        return requested
    if loop.ctx.outcome_claimed_met:
        return claimed
    return repeat if getattr(loop, "repeat_failure_signal", None) else None


def rung_is_due(loop, settings: dict) -> str | None:
    """Why a rung fires now (`interval` or a pull-forward event), or None.

    The interval counts from the last rung, whatever fired it: two rungs must never judge the
    same turns. A pull-forward ignores the interval but not an empty window, and stays raised
    until a window has a turn in it.
    """
    if not settings["enabled"]:
        return None
    ctx = loop.ctx
    if ctx.depth + 1 > min(settings["rung_height"], ctx.budgets.max_child_depth):
        return None            # the top rung answers to a person
    since = ctx.turn - ctx.last_rung_turn
    if (reason := pull_forward_reason(loop)) is not None:
        return reason if dispatch.worth_a_rung(since) else None
    return "interval" if since >= (ctx.next_rung_in or settings["turn_interval"]) else None


def _supervisor_prompt(evidence: dict, *, rung: int) -> str:
    """The brief a supervisor is started with. The dispatch rides as JSON on purpose: prose about
    the counts would let a summary stand in for them.
    """
    return (
        f"You are rung {rung} of an escalation ladder, supervising the run whose dispatch "
        f"follows. You did not do this work and the run below cannot see you.\n\n"
        f"Judge the work on the DISPATCH alone: the run's goal, the `say` line of every action "
        f"it took in the interval, the action-kind histogram, the repetition signals, its "
        f"Done-when lines and finish line, its budget meter, and its newest lines again under "
        f"`worker_says`. The {len(dispatch.WORKER_QUESTIONS)} `worker_questions` are YOURS to "
        f"answer FROM that evidence — the worker was never asked them and answered nothing. "
        f"Its account and the engine's counts are both there; where they disagree, the counts "
        f"are the evidence.\n\n"
        f"DISPATCH:\n```json\n{json.dumps(evidence, ensure_ascii=False, indent=2)}\n```\n\n"
        f"Answer with ONE directive and nothing else — your finish summary IS the directive, as "
        f"a JSON object:\n"
        f'  verdict: one of {", ".join(directive.VERDICTS)}\n'
        f'  disposition: one of {", ".join(directive.DISPOSITIONS)}\n'
        f"  instruction: at most {directive.MAX_INSTRUCTION_LINES} lines, and ONLY when the "
        f"disposition is not `continue`\n"
        f"  next_look: one line naming what you will look at next time\n"
        f"  next_rung_in: turns until the next escalation (at most the turn interval)\n\n"
        f"`continue` is the right answer for a run that is working, and it reaches the worker as "
        f"NOTHING AT ALL — a healthy run must never learn it is being watched, because a "
        f"repeated signal in a prompt becomes the thing the run optimizes against. Do not "
        f"rewrite the run's recipe or its instruction: you speak into its conversation the way "
        f"its user does, and a directive that redefines the job is the one thing you may not "
        f"send."
    )


def _evidence(loop, *, since_turn: int) -> dict:
    """The dispatch for this run's window, with the worker's three newest `say` lines again under
    `worker_says`: the newest intent is what a verdict turns on.
    """
    ctx = loop.ctx
    evidence = dispatch.build_dispatch(
        ctx.transcript.path, goal=dispatch.run_goal(loop), since_turn=since_turn, turn=ctx.turn,
        stopping=dispatch.stopping_conditions(loop), budget=ctx.meter())
    newest = [str(r.get("say") or "") for r in loop.turn_records[-3:]]
    return {**evidence, "worker_says": [say for say in newest if say]}


def escalate(loop, reason: str, settings: dict) -> None:
    """Run one rung at this turn boundary and act on what it says."""
    ctx = loop.ctx
    rung = ctx.depth + 1
    if missing := supervisor_pattern_missing(ctx.server):
        # Before the window is closed: a rung that cannot run must not consume turns nobody read.
        ctx.transcript.event("oversight_skipped", {"rung": rung, "reason": missing})
        return
    since = ctx.last_rung_turn
    evidence = _evidence(loop, since_turn=since)
    # The window is closed before the rung runs, so no other rung judges it even if this one fails.
    ctx.last_rung_turn = ctx.turn
    ctx.escalation_requested = False
    ctx.outcome_claimed_met = False
    interval, turns = settings["turn_interval"], settings["oversight_turns"]
    ctx.transcript.event("oversight_dispatch",
                         {"rung": rung, "reason": reason, "turn": ctx.turn,
                          "since_turn": since, "oversight_turns": turns})
    action = {"prompt": _supervisor_prompt(evidence, rung=rung),
              "workflow": SUPERVISOR_WORKFLOW, "model": "supervisor", "label": f"rung-{rung}"}
    sub = loop.subruns._start_child(action, mode=child.OVERSIGHT, prefix="rung",
                                    overrides={"turns": turns})
    if isinstance(sub, str):   # the reason it did not start, ordinary on a deep or spent tree
        ctx.transcript.event("oversight_skipped", {"rung": rung, "reason": sub})
        return
    sub.done.wait(timeout=float(min(60 * turns, _MAX_WAIT_S)))
    answer = (directive.parse_directive(sub.summary or "", cap=interval)
              if sub.status in ("ok", "partial") else None)
    if answer is None:
        ctx.transcript.event("oversight_no_directive", {"rung": rung, "status": str(sub.status)})
        return
    ctx.next_rung_in = answer.get("next_rung_in") or interval
    ctx.transcript.event("oversight_directive",
                         {"rung": rung, "verdict": answer["verdict"],
                          "disposition": answer["disposition"],
                          "next_rung_in": ctx.next_rung_in,
                          "next_look": answer.get("next_look", "")})
    if text := directive.render_directive(answer, rung=rung):
        inbox.file_message(ctx.routine.dir, text, via="oversight", source=f"rung-{rung}")


def at_boundary(loop) -> None:
    """The ladder's whole footprint on the turn boundary: fire a rung if one is due. A person's
    request comes first and needs no knob. Never raises.
    """
    try:
        settings = ladder_settings(loop.ctx)
        reason = switches.person_asked(loop) or rung_is_due(loop, settings)
        if reason is not None:
            escalate(loop, reason, settings)
    except Exception as exc:
        # A raise is not a rung that declined: it gets its own event, or a ladder that always
        # breaks would read as one that is never due.
        log.warning("oversight rung FAILED: %s", exc)
        try:
            loop.ctx.transcript.event("oversight_failed",
                                      {"error": f"{type(exc).__name__}: {exc}"})
        except Exception:
            log.warning("oversight: the failure could not be recorded either")
