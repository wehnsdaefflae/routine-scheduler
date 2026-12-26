"""PERFORM — run the action a rule's assist names, without spending a model turn.

Deliberately NOT a new execution path: the action is validated against the model's own schema
and the firing run's workflow tools ∩ capabilities, then routed through `route.dispatch_action`,
so a rule can do nothing its routine may not. It can do LESS: only `library/performable.py`'s
kinds, nothing that reaches a person or a machine, and nothing a gate would put to the operator —
the run asked no question, so none is asked for it. Every ending is an OBSERVATION the next turn
reads, marked as the rule's; it stops no chain, fires no hook and cannot fail the run.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from rsched.core.schema_guard import validate
from rsched.engine.asks import rootcheck
from rsched.engine.asks.exposure import exposable, secret_state
from rsched.engine.assists import assist, points
from rsched.engine.files import mediaops
from rsched.engine.loop.control import RunAborted, cancelled_for_turn
from rsched.engine.observations.render import live_observation
from rsched.engine.reminders import provenance
from rsched.execution import scripts
from rsched.library import performable
from rsched.machines.privilege import is_root
from rsched.machines.remote import REMOTE_UTIL
from rsched.permissions.admin import log_admin_action
from rsched.redaction import commandscreen
from rsched.runs.transcript import PERFORMED
from rsched.utils import calltree

from . import route
from .actionschema import ACTION_SCHEMA
from .canon import canon
from .scriptcall import script_home
from .validate import validate_action

if TYPE_CHECKING:
    from rsched.engine.loop.loop import EngineLoop

log = logging.getLogger("rsched.engine.actions.perform")

#: What a performed action's observation is tagged with in the transcript, so every reader can
#: tell a rule's action from the model's and from the user's (`user_command`).
OBS_FLAG = PERFORMED


def perform_due(loop: EngineLoop) -> None:
    """Perform what the rules that fired since the last turn boundary ask for, in order. Called
    at the boundary alone: the reply's own actions are over, so none of them waits on a rule's
    action, reads its effect unseen or is stopped by it.
    """
    for due in loop.assists.take_due():
        perform(loop, {"say": due.line, **(due.perform or {})},
                point=points.for_moment(due.moment), source=due.key,
                line=assist.rendered_line(due))


def perform(loop: EngineLoop, action: dict, *, point: str, source: str,
            line: str = "") -> dict:
    """Execute ONE authored action at `point`; record and deliver its observation, and return it.

    `source` is the assist that asked for it (`<rule>/<id>`) and `line` that rule's own words. An
    action that did not run comes back with an `error` naming why, recorded and delivered alike.
    """
    if not points.allows(point, "action"):      # a defect in the caller: nothing to tell the run
        return {"kind": OBS_FLAG,
                "error": (f"point {point!r} does not carry an `action` payload — "
                          f"the points that do: {list(points.ACTION_POINTS)}")}
    try:
        why = _refusal(loop, action)
        obs = ({"kind": OBS_FLAG, "error": why} if why
               else route.dispatch_action(loop, action, loop.ctx))
        if not why:
            provenance.observe(loop, action, obs)   # outside content entered, whoever fetched it
    except RunAborted:
        raise           # control flow, never a failed action
    except Exception as exc:
        log.exception("performed action from %r at %r failed", source, point)
        obs = {"kind": OBS_FLAG, "error": f"it failed: {exc}"}
    called = commandscreen.screened(canon(action))
    # under ONE key: a result may carry fields of any name (`util show` has a `source`)
    obs = {**obs, "assists": [source],
           OBS_FLAG: {"by": source, "point": point, "action": called, "line": line}}
    _deliver(loop, obs)
    if loop.admin_leg:      # the capability bypass is never silent
        log_admin_action(loop.ctx.server.routines_home, run_id=loop.ctx.run_id,
                         kind=str(action.get("kind")), brief=called[:200])
    return obs


def _deliver(loop: EngineLoop, obs: dict) -> None:
    """Record the observation and append it to the conversation, in the words a replay renders."""
    ctx = loop.ctx
    ctx.transcript.event("observation", mediaops.without_bytes(obs))
    msg: dict = {"role": "user", "content": live_observation(obs, ctx)}
    if obs.get("media"):
        msg["media"] = obs["media"]
    loop.messages.append(msg)
    ctx.write_status()


def _refusal(loop: EngineLoop, action: dict) -> str:
    """Why this action is not performed here and now; "" when it is."""
    if why := performable.problem({k: v for k, v in action.items() if k != "say"}):
        return why
    if loop._finish_reserved:
        return "the budget is spent, and only a finish may still run"
    if loop.grants is not None and loop.grants.deny(action):
        # not the denial's own words: they send the run to request what it never wanted
        return "this routine's permissions do not cover it"
    if problems := (validate(action, ACTION_SCHEMA)
                    or validate_action(action, allowed_kinds=loop.allowed_tools,
                                       grants=loop.grants)):
        return "; ".join(problems)
    if action["kind"] == "read_rule":
        return ""
    if cancelled_for_turn(loop.ctx)():      # keyed by the turn just over, so it would kill this too
        return "a person has just stopped a call of this turn"
    return _reaches_out(loop, action) or _would_ask(loop, action)


def _reaches_out(loop: EngineLoop, action: dict) -> str:
    """Why this call could reach a person or a machine, which only the run itself may do."""
    name, args = str(action.get("name") or ""), {str(a) for a in action.get("args") or []}
    grants, home = loop.grants, loop.ctx.server.libraries_home
    if action["kind"] == "script":
        where = script_home(loop.ctx, name)
        if where is not None and scripts.needs(where, name, home)[1]:
            return "the script reaches the network, and only the run itself may reach out with it"
        called = scripts.declared_calls(where, name) if where is not None else []
        reached = {u for c in called for u in calltree.util_needs(home, c).tree}
    elif action["kind"] == "util":
        sends = provenance.SEND_VERBS | set(grants.gated_verbs.get(name, {}) if grants else ())
        if args & sends:
            return "it could send something out, which only the run itself may do"
        # a util reserved for some verbs alone is open for the others, but not one that calls it
        reached = {name, *calltree.util_needs(home, name).tree}
        if REMOTE_UTIL not in reached:
            reached -= {name} - set(grants.gated_utils if grants else ())
    else:
        return ""
    if REMOTE_UTIL in reached:
        return "only the run itself sends work to a machine"
    reserved = sorted(reached & {*grants.gated_utils, *grants.gated_verbs}) if grants else []
    return (f"it reaches {', '.join(reserved)}, which only the run itself may use"
            if reserved else "")


def _would_ask(loop: EngineLoop, action: dict) -> str:
    """Why a gate would put this call to the operator, or spend what he allowed the run once."""
    ctx = loop.ctx
    if undecided := _undecided_secrets(ctx, action):
        return f"nobody has decided yet whether this routine may use {', '.join(undecided)}"
    if rootcheck.run_mode(ctx) == "any" and any(
            is_root(ctx.server, m) for m in rootcheck.bound_machines(ctx)):
        return "every call of this run is checked for risk first, and may need an approval"
    if ctx.granted_once:
        return "it could use up a permission given to the run for one action"
    return ""


def _undecided_secrets(ctx, action: dict) -> list[str]:
    """The secrets this call requires that nobody has decided about: `secretgate` would ask."""
    home, name = ctx.server.libraries_home, str(action.get("name") or "")
    if action["kind"] == "util":
        needs = calltree.util_needs(home, name)
        required, optional = needs.secrets, needs.optional
    elif action["kind"] == "script" and (where := script_home(ctx, name)) is not None:
        required, _net, optional = scripts.needs(where, name, home)
    else:
        return []
    return [s for s in exposable(ctx, required, optional) if secret_state(ctx, s) == "undecided"]
