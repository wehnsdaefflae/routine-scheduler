"""The model swap a run makes on itself: down to the cheap model for mechanical work, and back.

Only the run knows when its hard thinking is over, so it decides, through a side field that costs
no turn. The swap reassigns `ctx.routine.models["main"]`, which every turn resolves afresh, as the
console's mid-run switch does. Both positions name models the operator configured, so a run can
never move onto one nobody chose.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rsched.config.base import role_default_model
from rsched.engine.loop import enginenote

if TYPE_CHECKING:
    from rsched.engine.loop.run_context import RunContext

#: What a run may ask for: a position on the pair its operator configured, never a model name.
POSITIONS = ("cheap", "strong")

#: The `role_swap` side field; the model reads this description.
ROLE_SWAP_FIELD = {
    "type": "string", "enum": list(POSITIONS),
    "description": (
        "OPTIONAL, on any action: SWAP THE MODEL answering your own turns, from the next turn "
        "on — it rides this action at no turn cost. `cheap` serves your turns with this "
        "routine's tool-call model, for work you judge mechanical (a long gate wait, a batch of "
        "reads, bookkeeping you have already decided). `strong` puts the routine's main model "
        "back, for work that needs judgment again. You keep your whole context either way; only "
        "the model answering changes, and the transcript stamps which one answered each turn. "
        "Swap down the moment the remaining work stops needing you, and back up BEFORE the "
        "thinking starts — not after a cheap turn has already made the decision badly."),
}


def field_problems(action: dict) -> list[str]:
    """The schema enum's check, for a provider that does not constrain decoding. Whether the
    position can be served is `apply`'s to say: the run could not fix that by asking again.
    """
    want = action.get("role_swap")
    if want is None or want in POSITIONS:
        return []
    return [f"role_swap must be one of {list(POSITIONS)}"]


# Why there is no cheap model to swap to. Kept apart because their fixes are opposite.
UNSET = "unset"   # neither the routine nor the instance names a tool-call model
SAME = "same"     # every one that is named is the model `main` already resolves to


def _resolve(ctx: RunContext) -> tuple[str | None, str]:
    """`(cheap model, "")`, or `(None, UNSET | SAME)`.

    The routine's own `tool_call` comes before the instance's default, and the first that differs
    from what `main` resolves to wins: a routine whose own pair is one model still swaps down to
    the instance's cheap one.
    """
    models = ctx.routine.models
    server = ctx.server
    strong = ctx.configured_main or models.get("main") \
        or role_default_model(server, "main")[0]
    candidates = [c for c in (models.get("tool_call"), role_default_model(server, "tool_call")[0])
                  if c]
    for cheap in candidates:
        if cheap != strong:
            return cheap, ""
    return None, SAME if candidates else UNSET


def cheap_model(ctx: RunContext) -> str | None:
    """The cheap model this run's turns can be served from, or None when none differs from main."""
    return _resolve(ctx)[0]


def cheap_unservable(ctx: RunContext) -> str:
    """Why `cheap_model` answered None (`UNSET` or `SAME`), or "" when it found one."""
    return _resolve(ctx)[1]


def _target(ctx: RunContext, want: str) -> str | None:
    """The catalog model `main` should name for this position, or None when there is none. The
    strong one is what the first swap recorded, since a swap overwrites the routine's own.
    """
    if want == "cheap":
        return cheap_model(ctx)
    return ctx.configured_main or None


def apply(loop, action: dict) -> None:
    """Honour an accepted action's `role_swap`: the next completion is the first it changes.

    A position that cannot be served must not cost the run a turn, so the run is told and nothing
    else happens.
    """
    want = str(action.get("role_swap") or "")
    if want not in POSITIONS:
        return
    ctx = loop.ctx
    models = ctx.routine.models
    if ctx.configured_main is None:      # recorded once; "" records that none was configured
        ctx.configured_main = models.get("main") or ""
    target = _target(ctx, want)
    if not target:
        # The routine configures no `main`: removing the override restores the instance default.
        if want == "strong" and "main" in models:
            models.pop("main")
            enginenote.append(
                loop, "role_swap=strong: your turns are answered by this instance's default "
                      "model for the main role again (this routine configures none of its "
                      "own), from this turn's observation on. Your context is unchanged.")
            return
        tail = ("so your turns continue on the model that is answering them. "
                "Do not retry the swap.")
        if want == "cheap" and cheap_unservable(ctx) == SAME:
            enginenote.append(
                loop, f"role_swap={want} could not be served: this routine's tool_call model "
                      f"and this instance's default for it are both the same model as its "
                      f"main, so there is nothing cheaper to serve your turns from — {tail}")
        else:
            enginenote.append(
                loop, f"role_swap={want} could not be served: this routine configures no "
                      f"{'tool_call' if want == 'cheap' else 'main'} model and this instance "
                      f"sets no fleet default for it, {tail}")
        return
    if models.get("main") == target:
        return   # already there: a repeated swap needs no note
    models["main"] = target
    enginenote.append(
        loop, f"role_swap={want}: your turns are now answered by `{target}` (the "
              f"{'tool_call' if want == 'cheap' else 'main'} model for this routine), from this "
              "turn's observation on. Your context is unchanged. Swap back with "
              f"role_swap={'strong' if want == 'cheap' else 'cheap'} on any action.")
