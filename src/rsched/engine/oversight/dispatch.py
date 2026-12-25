"""What travels UP the escalation ladder: the dispatch a supervisor judges a run by.

Pure extraction from the transcript, the recipe and the meters; nothing here calls a model. A
dispatch carries the worker's own words beside the engine's counts and never merges them: a
drifted worker writes a coherent account of the drifted goal, and the gap between the two is
what a supervisor is there to see.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from rsched.engine.goals import goals
from rsched.engine.observations.outcome import is_failure
from rsched.library import donewhen
from rsched.runs import finishline
from rsched.runs.transcript import stream_events

#: What the supervisor answers about the worker from the evidence. About intent, not progress: a
#: progress question invites the drifted summary oversight exists to second-guess.
WORKER_QUESTIONS = (
    "What do you believe you have achieved since the last rung?",
    "What do you intend to do next, and why that?",
    "What are you stuck on?",
)

#: How many identical actions in one interval are a loop. Two is a retry.
REPETITION_AT = 3


def run_goal(loop) -> str:
    """What this run is for, verbatim: never a paraphrase and never its display label, against
    which no drift would show.

    A child run and a conversation carry the text they were started with. A scheduled run has
    none by design; its goal is the Done-when lines its finish is held to.
    """
    if instruction := str(loop.instruction or "").strip():
        return instruction
    rows = donewhen.read(loop.ctx.routine.dir)
    if not rows:
        return ""
    lines = "\n".join(f"- {row['id']} — {row['text']}" for row in rows)
    return f"This run is held to its recipe's own Done-when lines:\n{lines}"


def stopping_conditions(loop) -> list[str]:
    """What would make this run done, from the three sources the finish gate reads: the recipe's
    Done-when lines, the routine's open finish-line outcomes, and the goals a person asked for.
    Each line keeps its id, so a directive can name it.
    """
    ctx = loop.ctx
    out = [f"{row['id']} — {row['text']}" for row in donewhen.read(ctx.routine.dir)]
    out += [f"{o['id']} ({o['judge']} judges) — {o['text']}"
            for o in finishline.open_outcomes(finishline.load(ctx.routine.dir))]
    out += [f"{g['id']} (asked by a person) — {g['text']}"
            for g in goals.owed(list(ctx.goals))]
    return out


def _signature(action: dict) -> str:
    """What makes two actions the same call: every field but `say`, which a looping run often
    rewords around an identical one.
    """
    rest = {k: v for k, v in action.items() if k != "say"}
    return json.dumps(rest, sort_keys=True, ensure_ascii=False, default=str)


def _label(action: dict) -> str:
    kind, name = action.get("kind", "?"), action.get("name")
    return f"{kind}:{name}" if name else str(kind)


def _failed(observation: Any) -> bool:
    return isinstance(observation, dict) and (observation.get("ok") is False
                                              or is_failure(observation))


def read_actions(transcript: Path, *, since_turn: int) -> tuple[list[tuple[int, dict]], set[int]]:
    """Every action after `since_turn` as `(turn, action)`, and the turns on which an observation
    reported a failure.
    """
    actions: list[tuple[int, dict]] = []
    failed: set[int] = set()
    for event in stream_events(transcript):
        turn, payload = event.get("turn"), event.get("payload")
        if not isinstance(turn, int) or turn <= since_turn:
            continue
        if event.get("type") == "assistant_action" and isinstance(payload, dict):
            actions.append((turn, payload))
        elif event.get("type") == "observation" and _failed(payload):
            failed.add(turn)
    return actions, failed


def repetition_signals(actions: list[tuple[int, dict]], failed: set[int]) -> list[str]:
    """The two loop shapes the engine sees without asking the worker: one action emitted
    `REPETITION_AT` times or more, and a failed action retried unchanged, which is already a
    loop at two.
    """
    signatures = [_signature(action) for _, action in actions]
    first = {sig: action for sig, (_, action) in
             zip(reversed(signatures), reversed(actions), strict=True)}
    out = [f"the same {_label(first[sig])} action was emitted {n} times in this interval"
           for sig, n in Counter(signatures).most_common() if n >= REPETITION_AT]
    for i in range(1, len(actions)):
        (before, _), (turn, action) = actions[i - 1], actions[i]
        if signatures[i] != signatures[i - 1] or before not in failed:
            continue
        signal = (f"a {_label(action)} action failed at turn {before} and was retried "
                  f"unchanged at turn {turn}")
        if signal not in out:
            out.append(signal)
    return out


def worth_a_rung(turns_in_window: int) -> bool:
    """Whether a window of this width holds anything to judge. Zero turns do not; a window whose
    turns came to nothing does, because a stalled worker is itself the signal.
    """
    return turns_in_window > 0


def build_dispatch(transcript: Path, *, goal: str, since_turn: int, turn: int,
                   budget: dict | None = None, stopping: list[str] | None = None) -> dict:
    """What a rung is shown of the interval `(since_turn, turn]`. An interval without an action
    is still a dispatch.
    """
    actions, failed = read_actions(transcript, since_turn=since_turn)
    return {
        "goal": goal,
        "since_turn": since_turn,
        "turn": turn,
        "says": [str(action.get("say", "")) for _, action in actions],
        "histogram": dict(Counter(str(action.get("kind", "?")) for _, action in actions)),
        "repetition": repetition_signals(actions, failed),
        "stopping": stopping,
        "budget": dict(budget or {}),
        "worker_questions": list(WORKER_QUESTIONS),
    }
