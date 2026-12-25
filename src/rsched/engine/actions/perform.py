"""PERFORM — run ONE already-authored action at a hook point, without spending a model turn.

Deliberately NOT a new execution path: the action is validated against the model's own schema
and the firing run's workflow tools ∩ capabilities, then routed through `route.dispatch_action`
— never the executor directly, which would skip the call-time secret gate. So a hook can do
nothing its routine may not. There is no VETO: the result is an OBSERVATION, never a verdict,
and only a hold can stop an action (`points.ACTION_POINTS` cannot change control flow).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from rsched.core.schema_guard import validate
from rsched.engine.assists import points

from . import route
from .actionschema import ACTION_SCHEMA
from .validate import validate_action

if TYPE_CHECKING:
    from rsched.engine.loop.loop import EngineLoop

log = logging.getLogger("rsched.engine.actions.perform")

#: What a performed action's observation is tagged with in the transcript, so every reader can
#: tell a hook's action from the model's and from the user's. `user_command` is the user's flag
#: on the same seam; this is the hook's.
OBS_FLAG = "hook_action"


def perform(loop: EngineLoop, action: dict, *, point: str, source: str) -> dict:
    """Execute ONE authored action at `point`, returning its observation.

    `source` says who authored it (a rule id, a routine slug, a feature name) and rides the
    transcript so a performed action is never anonymous — the question "what ran here, and who
    said so" has to be answerable off the record alone.

    Every failure is absorbed into the observation: a hook layer live in every run must not be
    able to kill one, and a failing action yields an `error` key while the action the run was
    about to take still runs. The caller decides what to do with the returned observation; this
    function does not render and does not deliver.
    """
    ctx = loop.ctx
    if not points.allows(point, "action"):
        return {"kind": OBS_FLAG, "point": point, "source": source,
                "error": (f"point {point!r} does not carry an `action` payload — "
                          f"the points that do: {list(points.ACTION_POINTS)}")}
    try:
        problems = (validate(action, ACTION_SCHEMA)
                    or validate_action(action, allowed_kinds=loop.allowed_tools,
                                       grants=loop.grants))
        if problems:
            return {"kind": OBS_FLAG, "point": point, "source": source,
                    "error": "; ".join(problems)}
        obs = route.dispatch_action(loop, action, ctx)
    except Exception as exc:  # a hook must never fail the run it fires in
        log.exception("hook action from %r at %r failed", source, point)
        return {"kind": OBS_FLAG, "point": point, "source": source,
                "error": f"hook action failed: {exc}"}
    ctx.transcript.event("observation", {**obs, OBS_FLAG: True, "point": point,
                                         "source": source})
    # a performed action is a real, observed action — it grounds a later model finish exactly as
    # a slash command does (the fabrication guard rejects a finish only when NOTHING ran)
    loop.executed_actions += 1
    return obs
