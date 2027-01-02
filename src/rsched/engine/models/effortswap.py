"""The REASONING EFFORT a run sets on itself: down for mechanical turns, back up to think.

`role_swap`'s sibling. That one changes WHICH model answers; this one changes how hard the same
model works, and for the same reason — only the run knows when its hard thinking is over, so it
decides, through a side field that costs no turn. The level is written to
`ctx.routine.efforts["main"]`, which `registry.for_model` re-resolves every turn, exactly as the
console's mid-run switch writes it (`engine/loop/switches.apply_model_switch`).

Unlike a role swap this one names a LEVEL outright rather than a position, because the levels are
the operator's own configured vocabulary (`config.EFFORT_LEVELS`) and every one of them can be
served: a swap here can never be unservable, so it never has to say why it did nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rsched.config.base import EFFORT_LEVELS
from rsched.engine.loop import enginenote

if TYPE_CHECKING:
    from rsched.engine.loop.run_context import RunContext

#: The role whose effort a run may set on itself: the one answering its own turns.
ROLE = "main"

#: The `effort_swap` side field; the model reads this description.
#:
#: The warning is not decoration. token-lab's Exp #17 measured where a low level breaks: turns
#: needing a DEDUCTIVE STEP, and the signal is "requires-a-deductive-step", never "looks short".
#: The saving it quotes is the corrected one — −25.9% billed output per VERIFIED unit, not the
#: −63% that circulated on a cost-only axis (Exp #28).
EFFORT_SWAP_FIELD = {
    "type": "string", "enum": list(EFFORT_LEVELS),
    "description": (
        "OPTIONAL, on any action: SET HOW HARD YOU THINK from the next turn on, at no turn cost "
        "and with your context untouched — `role_swap`'s sibling, which changes the model "
        "instead. Lower it for turns you have already decided (a long wait, a batch of reads, "
        "bookkeeping); RAISE IT BACK BEFORE a turn that has to WORK SOMETHING OUT, which is "
        "where a low level measurably breaks — the test is the deductive step, never whether "
        "the turn looks short."),
}


def field_problems(action: dict) -> list[str]:
    """The schema enum's check, for a provider that does not constrain decoding."""
    want = action.get("effort_swap")
    if want is None or want in EFFORT_LEVELS:
        return []
    return [f"effort_swap must be one of {list(EFFORT_LEVELS)}"]


def current(ctx: RunContext) -> str:
    """The level this run's own turns are served at, or "" when none is set anywhere."""
    return str(ctx.routine.efforts.get(ROLE) or "")


def apply(loop, action: dict) -> None:
    """Honour an accepted action's `effort_swap`: the next completion is the first it changes.

    A level already in force changes nothing and says nothing: a run repeating the field on
    every action of a batch must not fill its own notes with it.
    """
    want = str(action.get("effort_swap") or "")
    if want not in EFFORT_LEVELS:
        return
    ctx = loop.ctx
    if current(ctx) == want:
        return
    ctx.routine.efforts[ROLE] = want
    enginenote.append(
        loop, f"effort_swap={want}: your turns are answered at reasoning effort `{want}` from "
              "this turn's observation on. Your context and the model answering are unchanged. "
              "Raise it again with effort_swap on any action before a turn that has to work "
              "something out.")
