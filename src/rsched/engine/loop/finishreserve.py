"""The RESERVED FINISH TURN — the engine never ends a run the model could have ended itself.

The FIRST budget violation spends a one-time reserved turn with the schema narrowed to `finish`,
so the run ends in ITS OWN words; only a second violation force-finishes. A budget is therefore
overrun by at most one turn, and the summary is always the model's. A raise that clears the
violation gives the reserve back.
"""

from __future__ import annotations

from rsched.engine.actions.kindsurface import effective_kinds, schema_for_kinds

from . import enginenote


def reserve(loop, spent: dict) -> None:
    """Spend the reserved finish turn: one more turn, schema narrowed to `finish`.

    Spent at most once per BUDGET WINDOW (the caller force-finishes on a second violation).
    Unlike the once-only guards (engine/loop/guardscope.py), a resumed leg gets a fresh budget
    window and a fresh reserve. `spent` (`ctx.budget_spent()`) is KEPT on the loop so the
    record can say WHICH budget ended the run.
    """
    loop._finish_reserved = True
    loop._budget_spent = spent
    # ALWAYS_KINDS keeps `report` reachable here; using the reserve on one costs the run
    # its authored summary (the next violation force-finishes), which is the model's call.
    loop.action_schema = schema_for_kinds({"finish"})
    # The narrowed grammar is the point: re-arm it if a repeat streak shed it, for good or
    # for the next turns.
    loop._schema_off = False
    loop._shed_schema_turns = 0
    text = (f"OBSERVATION (budget spent): {spent['message']}. This is your LAST turn — the "
            "engine executes nothing else. Reply with `finish`, status `partial` if work is "
            "unfinished, and put everything that matters into the summary: what you "
            "established, what changed on disk, and precisely where to pick up. Be honest in "
            "your response: name what is unfinished, what you could not get working and what "
            "you found wrong — this is the ending where a flaw is easiest to leave out and "
            "most expensive to lose. That summary is all that survives.")
    # `budget` names the resource on the record (measures/frictions.py reads it back): the text
    # says it to the model, the key says it to every reader that is not one.
    loop.ctx.transcript.event("user_injection", {"text": text, "source": "engine",
                                                 "budget": spent.get("resource")})
    loop.messages.append({"role": "user", "content": text})


def withdraw(loop) -> None:
    """Give the reserve back when a live budget RAISE cleared the violation.

    Asked right after `budgets` is adopted (the loop's own check ran before the boundary). If
    nothing is over its limit: flag cleared, the FULL action schema restored, and an engine
    note saying so. A raise too small to clear the violation changes nothing.
    """
    if not loop._finish_reserved or loop.ctx.budget_spent():
        return
    loop._finish_reserved = False
    loop._budget_spent = None
    loop.action_schema = schema_for_kinds(effective_kinds(loop.allowed_tools, loop.grants))
    enginenote.append(loop, "the budget you were over has been RAISED, so the reserved finish "
                            "turn is withdrawn: this is no longer your last turn and every "
                            "action kind is available again. Carry on with the work.")
