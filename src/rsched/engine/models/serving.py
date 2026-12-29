"""Which model answers this turn: the head of the regular fallback chain, or the uncensored model
that takes a refused turn over.

One `Serving` holds the answer and everything a turn's recovery has already tried. Every switch
goes through `adopt`, because a prompt fitted to the failed model's window may not fit the next.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rsched.config import ModelRef
from rsched.endpoints import failover
from rsched.engine.files.mediafallback import media_preflight
from rsched.engine.prompt import schemaindex
from rsched.engine.prompt.window import compact_if_needed, override_window

from . import refusal

#: One member of a fallback chain: the endpoint adapter and the resolved model.
type Member = tuple[Any, ModelRef]


@dataclass
class Serving:
    """The model answering one turn, and what that turn's recovery has already spent. Built anew
    at every turn head, so each allowance is per turn.
    """

    chain: list[Member]
    endpoint: Any
    ref: ModelRef
    #: The model ROLE the turn is attributed to: `main`, or `uncensored` once a takeover serves.
    role: str = "main"
    #: The turn met a refusal, so its accepted action must not reset the back-off episode.
    keeps_episode: bool = False
    #: A refusal was already handed to the takeover: one engagement per turn, whatever found it.
    takeover_tried: bool = False
    #: Empty replies in a row.
    empties: int = 0
    #: When this turn first found its provider down with no other model left (`outage.py`).
    outage_since: float | None = None
    #: Shrink-and-retry recoveries per `(endpoint, model)` (`overflow.py`).
    oversize_attempts: dict[tuple[str, str], int] = field(default_factory=dict)

    @property
    def label(self) -> str:
        """The serving model as the records name it."""
        return self.ref.name or self.ref.model


def serve_turn_head(loop) -> Serving:
    """The model this turn starts on, its window corrected and the prompt fitted to it.

    While a back-off window is open that is the uncensored model on a chain of its own, so a hard
    failure never walks the regular chain. Otherwise the regular chain serves.
    """
    ctx = loop.ctx
    if (takeover := refusal.takeover_turn(ctx)) is not None:
        serving = Serving([takeover], *takeover)
        hand_over(loop, serving, takeover)
        _contract_if_unenforced(loop, serving)
        return serving
    chain = ctx.registry.for_model_chain("main", ctx.routine.models, ctx.routine.efforts)
    if not ctx.configured_model and chain:
        # Recorded once: `main_model` follows every switch, and a failure verdict has to name
        # the model the routine was given.
        head = chain[0][1]
        ctx.configured_model = f"{head.endpoint}/{head.model}"
    member = failover.pick(chain)
    serving = Serving(chain, *member)
    adopt(loop, serving, member)
    _contract_if_unenforced(loop, serving)
    return serving


def adopt(loop, serving: Serving, member: Member) -> None:
    """Serve the turn from `member` from here on: with this run's correction of its window, named
    in status.json, and with the prompt fitted to it.
    """
    endpoint, ref = member
    serving.endpoint, serving.ref = endpoint, override_window(loop, ref)
    loop.ctx.main_model = f"{serving.ref.endpoint}/{serving.ref.model}"
    compact_if_needed(loop, serving.endpoint, serving.ref)


def hand_over(loop, serving: Serving, member: Member) -> None:
    """Give the turn to the uncensored model.

    It is chosen without asking whether it can see images, or a refused image turn would have no
    takeover at all. So its media becomes text first, before `adopt` sizes the prompt.
    """
    media_preflight(loop, member[1])
    adopt(loop, serving, member)
    serving.role = "uncensored"
    serving.keeps_episode = True


def refer_refusal(loop, serving: Serving, refused: str) -> bool:
    """Record the serving model's refusal and hand the turn to the uncensored model. False when
    none can serve it, and the caller keeps its ordinary recovery.
    """
    ref = serving.ref
    _, target = refusal.engage_takeover(loop.ctx, refusal=refused, where="loop",
                                        model=serving.label, refusing=(ref.endpoint, ref.model))
    if target is None:
        return False
    hand_over(loop, serving, target)
    return True


def _contract_if_unenforced(loop, serving: Serving) -> None:
    """Give a run whose prompt holds only the field index the full action contract, on a turn
    neither the wire nor the prompt states it, and fit the prompt again around it. The uncensored
    model is the likeliest to need it: its endpoint often refuses a response format.
    """
    if schemaindex.turn_needs_the_contract(loop, serving.endpoint, serving.ref.context_tokens):
        schemaindex.send_the_contract(loop, loop.action_schema)
        compact_if_needed(loop, serving.endpoint, serving.ref)
