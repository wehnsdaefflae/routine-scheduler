"""What RIDES an observation message, in the order the model reads it.

Every layer that wants to reach the model without spending a turn appends here, and the ORDER
is prompt surface. Each tail is free — it rides a message the run was getting anyway — which is
also the constraint on adding one: the tail is scarce attention shared with the budget
remainder and the rule assists, so a tail belongs here only if it can say when it is NOT worth
firing.
"""

from __future__ import annotations

from typing import Any

from rsched.engine.actions.canon import canon
from rsched.engine.asks import grantoverlay
from rsched.engine.assists import assist
from rsched.engine.budgets import turnwindow
from rsched.engine.loop import repetition
from rsched.engine.loop.repetition import REPEAT_FAIL, REPEAT_WARN
from rsched.engine.memory import notes, recall
from rsched.engine.reminders import layer as reminders
from rsched.engine.reminders import ops as reminder_ops
from rsched.library.assists import Assist
from rsched.playground import runtime as playground_runtime

#: Turns between repeats of the history pointer once an archive exists.
HISTORY_NOTE_EVERY = 10


def compose(loop: Any, action: dict, obs: dict, fired: list[Assist], *,
            held: bool, streak: int, poll_s: float) -> str:
    """Everything that rides THIS observation. "" when nothing applies."""
    # `remind` side fields, applied AFTER the hold check so a reminder authored this turn
    # can never hold the action it rode on.
    text = reminder_ops.apply_ops(loop, action, poll_s=poll_s)
    # Reminders on non-action triggers (`result`, `prose`, `turn:*`) cannot hold; they ride.
    text += reminders.at_observation(loop, action, obs)
    text += assist.tail(fired)   # the observation-moment assists
    # What this turn's `note` lost to the cap, so a clipped note never reaches the next run's
    # digest as a fraction of itself with its author untold.
    text += notes.clip_notice(action)
    # An overlapping archived topic, then an overlapping note the routine already wrote: each a
    # pointer rather than a fetch, above a floor and under its own cooldown.
    text += recall.at_observation(loop, action, obs)
    text += recall.at_memory(loop, action, obs)
    # The playground's experimental helper layer, only for a conversation that carries
    # `playground: {on: true}`: "" for every production run, and it never raises.
    text += playground_runtime.at_observation(loop, action, obs, canon)
    # An `allow once` grant is spent by USE, not attempt — a HELD action never reached the
    # executor, and re-emitting it is the confirmation to proceed.
    if not held and (spent := grantoverlay.consume_once_grants(loop, action, obs)):
        text += grantoverlay.spent_notice(loop, spent, action, obs)
    if REPEAT_WARN <= streak < REPEAT_FAIL:
        text += _repeat_warning(loop, streak)
    text += repetition.after(loop, action, obs)   # a cycle, varied failures, a same result
    if warning := loop.ctx.budget_warning():
        text += turnwindow.converge(warning)
    # What is LEFT, as a fact — here, since the harness contract is composed once.
    text += turnwindow.budget_tail(loop.ctx)
    if loop._history_active:
        loop._hist_note_countdown -= 1
        if loop._hist_note_countdown <= 0:
            text += loop._history_note
            loop._hist_note_countdown = HISTORY_NOTE_EVERY
    return text


def _shed_grammar(loop: Any) -> None:
    """The repeat streak's escape hatch: the next reply runs schema-free, and after two sheds
    the provider grammar stays off for the rest of the run — it is suppressing fields.
    """
    loop._shed_schema_turns = 1   # re-arms on every further repeat
    loop._sheds += 1
    if loop._sheds >= 2 and not loop._schema_off:
        loop._schema_off = True
        loop.ctx.transcript.event("error", {
            "where": "schema", "attempt": 0,
            "message": "provider response-format disabled for the rest of the "
                       "run: repeat-streak shedding rescued it twice — the "
                       "grammar is suppressing fields for this model"})


def _repeat_warning(loop: Any, streak: int) -> str:
    """The repeat-streak tail. It promises a schema-free reply, so it sheds the grammar too."""
    _shed_grammar(loop)
    return (f"\n[ENGINE WARNING: this exact action has now run "
            f"{streak} times in a row — {REPEAT_FAIL} identical "
            "actions fail the run. Change course. The structured-output "
            "constraint is lifted for your next reply: emit ONE JSON object "
            "and include every field the action needs (args, content, …).]")
