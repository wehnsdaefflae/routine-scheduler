"""The three NUDGES the loop gives a run about its own behaviour.

Prompt surface rather than control flow, so kept apart from the turn state machine in `loop.py`.

`build_util_reminder` is the ONE-SHOT pointer to the util catalog and the route for a missing
util, appended to the first user message only (the kickoff, or a resume's engine note).
`repeat_streak` counts identical consecutive actions and, at the warned streak, files one
`wrong_turn_detected` health event (`engine/loop/wrongturn.py`) — a measurement only.
`reserve_finish` is the important one: the FIRST budget violation spends a one-time reserved
turn with the schema narrowed to `finish`, so the run authors its own summary. The engine never
ends a run the model could have ended itself — a run overruns a budget by at most one turn, and
the summary is always the model's.
"""

from __future__ import annotations

import hashlib
import json

from . import wrongturn

REPEAT_FAIL = 5


def build_util_reminder(loop) -> str:
    # One-shot nudge appended to the FIRST user message only (kickoff / resume note): the
    # catalog sits in CAPABILITIES and a failed util call carries its own repair hint, so a
    # per-turn copy would be rent without information.
    if loop.allowed_tools is not None and "util" not in loop.allowed_tools:
        return ""
    if loop.grants.allows_kind("write_util"):
        create = ("write_util to create/revise one"
                  + (" (needs the user's approval first)"
                     if loop.grants.needs_confirm(creating=True) else ""))
    else:
        create = ("note the gap with a deferred ask_user — the write_util capability "
                  "is switched off for this routine")
    return ("\n[tools: the CAPABILITIES catalog lists the global utils; run `util "
            f"name=list args=[\"<name>\"]` for one util's exact usage; "
            f"if none fits, {create}.]")


def reserve_finish(loop, spent: dict) -> None:
    """Spend the reserved finish turn: one more turn, schema narrowed to `finish`, so the
    run ends in ITS OWN words (its handover, or a conversation's reply) instead of an engine
    string. Spent at most once per BUDGET WINDOW (the caller force-finishes on a second
    violation), so a budget is overrun by exactly one turn. Unlike the once-only guards
    (engine/loop/guardscope.py), a resumed leg gets a fresh budget window and a fresh reserve.

    `spent` (`ctx.budget_spent()`) is KEPT on the loop so the record can say WHICH budget
    ended the run.
    """
    from rsched.engine.actions.kindsurface import schema_for_kinds

    loop._finish_reserved = True
    loop._budget_spent = spent
    # ALWAYS_KINDS keeps `report` reachable here; using the reserve on one costs the run
    # its authored summary (the next violation force-finishes), which is the model's call.
    loop.action_schema = schema_for_kinds({"finish"})
    loop._schema_off = False   # the narrowed grammar is the point — re-arm it if shed
    # A repeat-streak may have shed the schema for the next turns; the reserved turn's whole
    # point is the finish-only grammar, so the shed counter is cleared with the flag.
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


def repeat_streak(loop, action: dict) -> int:
    """How many times this exact action (narration aside) has now landed in a row.

    At `wrongturn.WARN_STREAK` — the streak the loop already warns about — it also files ONE
    `wrong_turn_detected` health event: each action is schema-valid, yet the run has stopped
    moving. Filed at the onset only, and a MEASUREMENT: the warning, the schema shedding and
    `REPEAT_FAIL` are unaffected.
    """
    key = {k: v for k, v in action.items() if k != "say"}
    digest = hashlib.sha1(json.dumps(key, sort_keys=True).encode("utf-8"),
                          usedforsecurity=False).hexdigest()
    loop.repeat_hashes.append(digest)
    streak = 0
    for h in reversed(loop.repeat_hashes):
        if h != digest:
            break
        streak += 1
    if streak == wrongturn.WARN_STREAK:
        wrongturn.record(loop.ctx, "action_repeat", turn=loop.ctx.turn, streak=streak,
                         detail=f"the same {action.get('kind')} action landed {streak} times "
                                "in a row — every one schema-valid, the run not moving")
    return streak
