"""ROUTING — which handler owns which kind, and the gates a call passes on its way there.

`dispatch_action` is the one seam every executed action crosses — the model's, a slash
command's and a hook's alike. A gate applied on one path and not another is one a flag walks
around, so the call-time secret gate runs here for the foreground call AND on a backgrounded
call's starting turn. A handler that raises costs the run one error observation, never the run.
`dispatch_checked` adds the root command check, for a run's own action.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from rsched.engine.asks import batch, protocol, rootcheck, secretgate
from rsched.engine.background.calls import runner
from rsched.engine.children import detach
from rsched.engine.finish import donothing
from rsched.engine.goals import goalops
from rsched.engine.jobs import ops as jobops
from rsched.engine.loop.control import POLL_S, RunAborted
from rsched.engine.observations.outcome import is_failure

from . import authoring, childfields, executor, manage_lane, outbound, pathecho, thenscript
from .create_routine.handler import handle_create_routine

if TYPE_CHECKING:
    from rsched.engine.loop.loop import EngineLoop
    from rsched.engine.loop.run_context import RunContext

log = logging.getLogger("rsched.engine.actions.route")


def dispatch_action(loop: EngineLoop, action: dict, ctx: RunContext) -> dict:
    """Route ONE validated action to the handler that owns its kind, and return its observation.

    A handler that RAISES becomes an error observation the run can read and route around: the
    traceback goes to the log and the transcript's `error` stream. `RunAborted` (control flow)
    and every BaseException pass through.
    """
    try:
        if action.get("background"):
            # `validate_action` already judged the kind deferrable. Every call-time gate the
            # foreground applies runs HERE, on the starting turn; a refusal or a pending
            # request becomes this turn's observation.
            gated = _gate_for_background(loop, action)
            if gated is not None:
                return gated
            return loop.background.start(action, ctx)
        # Annotated here because this is the one return every routed action passes through.
        return pathecho.annotate(action, _route(loop, action, ctx), ctx)
    except RunAborted:
        raise
    except Exception as exc:
        log.exception("action %s raised in its handler", action.get("kind"))
        message = f"{type(exc).__name__}: {exc}"
        ctx.transcript.event("error", {"where": "dispatch", "kind": action.get("kind"),
                                       "message": message}, turn=ctx.turn)
        return {"kind": action.get("kind"), "engine_error": True,
                "error": f"{message} — a defect in the engine, not in your input. Do not "
                         "repeat the identical action; work around it, and report it if "
                         "the task depends on it."}


def dispatch_checked(loop: EngineLoop, action: dict, ctx: RunContext) -> dict:
    """`dispatch_action` for a RUN's own action: first the root command check, which may hold
    any kind — a backgrounded call on its starting turn too. An operator's slash command is not
    the run's, and goes to `dispatch_action` unchecked.
    """
    return rootcheck.gate(loop, action) or dispatch_action(loop, action, ctx)


#: The call-time secret gate a kind passes before it runs, whichever path runs it: `_gated` asks
#: it in the foreground, `_gate_for_background` on a deferred call's STARTING turn.
_SECRET_GATES = {
    "util": secretgate.gate_util_secrets,
    "script": secretgate.gate_script_secrets,
}


def _gate_for_background(loop: EngineLoop, action: dict) -> dict | None:
    """The gate a backgroundable kind must pass on the STARTING turn, or None.

    The secret gate may file a BLOCKING ask, which a thread cannot wait on — so it runs here,
    synchronously. The flag defers only the work, never the decision.
    """
    gate = _SECRET_GATES.get(action["kind"])
    return gate(loop, action, poll_s=POLL_S) if gate else None


def _gated(loop: EngineLoop, action: dict, ctx: RunContext) -> dict:
    """A `util` or `script` call behind its secret gate: per-routine secret exposure is decided
    at CALL time. The gate asks, refuses or passes; passing, the call runs on the executor the
    background thread uses too.
    """
    kind = action["kind"]
    return _SECRET_GATES[kind](loop, action, poll_s=POLL_S) or runner(kind)(action, ctx)


def _then_script(loop: EngineLoop, action: dict, script: dict, ctx: RunContext) -> dict:
    """A write or edit, then — only when it landed — the `script` riding it, behind the same
    secret gate a bare script call passes.

    The change decides alone whether the script runs, and a script that fails leaves the change
    in place: the observation reports both, exactly as two separate actions would have. The
    script's observation rides the change's under `thenscript.FIELD`; a skipped one leaves
    `thenscript.SKIPPED` instead.
    """
    change = executor.dispatch({k: v for k, v in action.items() if k != thenscript.FIELD}, ctx)
    if is_failure(change):
        return {**change,
                thenscript.SKIPPED: f"the {action['kind']} did not land, so the script did not "
                                    "run — fix the change, then run the script"}
    return {**change, thenscript.FIELD: _gated(loop, script, ctx)}


#: The kinds whose handler is a STRAIGHT mapping: nothing gates the call and no field chooses
#: between handlers. Each entry looks its handler up when called, exactly as a branch would.
_HANDLERS: dict[str, Callable[[Any, dict, Any], dict]] = {
    "write_util": lambda loop, a, _ctx: authoring.handle_write_util(loop, a, poll_s=POLL_S),
    "remove_util": lambda loop, a, _ctx: authoring.handle_remove_util(loop, a, poll_s=POLL_S),
    "write_rule": lambda loop, a, _ctx: authoring.handle_write_rule(loop, a, poll_s=POLL_S),
    "schedule_run": lambda loop, a, _ctx: outbound.handle_schedule_run(loop, a),
    "report": lambda loop, a, _ctx: outbound.handle_report(loop, a),
    "detach": lambda _loop, a, ctx: detach.handle_detach(ctx, a),
    "create_routine": lambda _loop, a, ctx: handle_create_routine(ctx, a),
    "manage_lane": lambda _loop, a, ctx: manage_lane.handle_manage_lane(ctx, a),
    "job": lambda loop, a, _ctx: jobops.handle_job(loop, a),
    "goal": lambda loop, a, _ctx: goalops.handle_goal(loop, a),
    # nothing was due: dispatches like any kind, and grounds no finish (donothing.py)
    "do_nothing": lambda _loop, a, _ctx: donothing.handle(a),
    "children": lambda loop, _a, _ctx: loop.children.status_table(),
    "wait": lambda loop, a, _ctx: loop.children.wait(a, poll_s=POLL_S, aborted=loop._aborted),
}


def _route(loop: EngineLoop, action: dict, ctx: RunContext) -> dict:  # noqa: PLR0911 — one exit per kept branch
    """The observation of the handler that owns `action`'s kind: `_HANDLERS`, then the branches
    below — each kept because its gate or its choice of handler reads more than the kind —
    then the effect kinds' `executor.dispatch`. `shell` has no branch on purpose: it declares no
    secrets, so no call-time gate applies.
    """
    kind = action["kind"]
    if (handler := _HANDLERS.get(kind)) is not None:
        return handler(loop, action, ctx)
    if kind == "ask_user":
        # several `questions` in one action go to the batch handler
        ask = batch.handle if action.get("questions") else protocol.handle_ask
        return ask(loop, action, poll_s=POLL_S)
    if kind in _SECRET_GATES:
        return _gated(loop, action, ctx)
    if (script := thenscript.riding(action)) is not None:
        return _then_script(loop, action, script, ctx)
    if kind == "child":
        # ONE kind, its scheduling in `mode`; parallel and sequential keep two handlers.
        if childfields.mode_of(action) == "sequential":
            return loop.children.start_sequential(action)
        return loop.children.start_parallel(action)
    if kind == "kill":
        # Two namespaces: `handle` is a background call, `n` a sub-workflow; `validate_action`
        # already refused neither-and-both.
        if str(action.get("handle") or "").strip():
            return loop.background.cancel(str(action["handle"]).strip())
        return loop.children.kill(action["n"])
    return executor.dispatch(action, ctx)
