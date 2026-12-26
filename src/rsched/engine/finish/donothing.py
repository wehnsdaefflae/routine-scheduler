"""What GROUNDS a finish — and the `do_nothing` action, which grounds nothing.

`loop.executed_actions` counts the observations a top-level `finish(ok)` may rest on against
the fabrication guard (`rungs.py`), and `loop.executed_kinds` which kinds they were, for the
claim guard. `grounds_a_finish` is the one predicate, asked by the live loop and by the resume
rebuild alike. `do_nothing` records "nothing was due" as a turn — its reasoning is `say` — and
is deliberately NOT counted: counting it would let any run pass the guard by writing one word.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rsched.runs.transcript import is_hold, is_performed

#: Observation kinds that dispatched but establish nothing a finish could rest on (a hold,
#: owned by `engine/loop/hold.py`, never dispatched at all). `outcome_unknown`
#: (`engine/loop/unknownoutcome.py`) records a result that was NEVER KNOWN.
NON_GROUNDING_KINDS = frozenset({"do_nothing", "outcome_unknown"})


def grounds_a_finish(obs: dict) -> bool:
    """May this observation ground a top-level `finish(ok)`?

    False for an action the engine did not run (a hold), for one whose whole content is a
    statement about there being nothing to run (`do_nothing`), and for one the engine performed
    for a rule: a run that did nothing itself must not finish on it. The live loop and the resume
    rebuild both ask this one predicate, so the counter means the same in both.
    """
    return (bool(obs) and not is_hold(obs) and not is_performed(obs)
            and obs.get("kind") not in NON_GROUNDING_KINDS)


def record_grounding(loop: Any, action: dict, obs: dict) -> None:
    """The LIVE counterpart of `grounding_from`: count this observation and remember its KIND.

    A `rejected` observation (the reserved finish turn's refusal) ran nothing, so its kind may
    not back a claim.
    """
    loop.executed_actions += 1
    if not obs.get("rejected"):
        loop.executed_kinds.add(action.get("kind", "?"))


def grounding_from(events: Iterable[dict]) -> tuple[int, set[str]]:
    """What a transcript's observations ground: (how many, which KINDS).

    The resume's counterpart to `record_grounding`. The KINDS half feeds the claim guard
    (`actionclaims.unbacked_action_claims`), which would otherwise reject every claim the
    earlier leg's actions back. A `rejected` observation counts for neither, and a user's slash
    command only for the count, as live: what the user did backs no claim of the run's.
    """
    count, kinds = 0, set[str]()
    for e in events:
        if e.get("type") != "observation":
            continue
        payload = e.get("payload") or {}
        if payload.get("rejected") or not grounds_a_finish(payload):
            continue
        count += 1
        if (kind := payload.get("kind")) and not payload.get("user_command"):
            kinds.add(kind)
    return count, kinds


def handle(action: dict) -> dict:
    """Record the statement. The reasoning is echoed back so the run reads what it just
    recorded rather than a bare acknowledgement.
    """
    return {"kind": "do_nothing", "reasoning": str(action.get("say") or "").strip()}
