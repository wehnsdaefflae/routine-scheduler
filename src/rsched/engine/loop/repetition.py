"""A run REPEATING itself — the identical streak, and the shapes that streak cannot see.

Every action here is individually valid; what is read is the run's recent SHAPE: one action
landing again and again, a CYCLE of two to four taking turns, DIFFERENT calls of one kind
failing in a row, and a large result identical to one the run still holds. Each onset files one
`wrong_turn_detected` row (`wrongturn.py`) — a warning, never an ended run. The state is NOT
rebuilt on a resume: every reading is about the last few actions, so a fresh leg misses at most
one onset.
"""

from __future__ import annotations

import hashlib
import json
from collections import deque
from dataclasses import dataclass, field

from rsched.engine.actions.sidefields import SIDE_FIELDS
from rsched.engine.observations.outcome import is_failure
from rsched.engine.observations.render import format_observation
from rsched.runs.transcript import is_hold

from . import wrongturn

#: Identical consecutive actions before the loop warns the run, and before it ends it.
REPEAT_WARN = 3
REPEAT_FAIL = 5

#: Cycle lengths read. 1 is the identical streak's; past 4 a "cycle" is a plan.
CYCLE_PERIODS = (2, 3, 4)

#: Different failing calls of one kind, in a row, before the run is told to stop varying —
#: guessing at a fix instead of reading the error. `shell` is exempt: distinct red commands
#: are diagnosis.
VARIED_FAILS = 3

#: The smallest result worth standing in for — below it the stub is not shorter.
SAME_MIN_CHARS = 512

#: Kinds whose job is to wait for something to change: never part of a cycle.
_WAITING = frozenset({"wait", "children", "ask_user", "finish", "do_nothing"})

#: Kinds whose result may be replaced by the same-result line: reads and calls whose output
#: is the whole point, never a write's confirmation or a decision's record.
STUB_KINDS = frozenset({"read_file", "memory_read", "read_rule", "util", "script", "shell",
                        "websearch", "code_search"})

#: Side fields that ride an action without changing what it does. Derived from the tuple that
#: OWNS them, so a new one is not a word to be remembered here as well.
_SIDE = frozenset({"say", *SIDE_FIELDS})


@dataclass
class Shape:
    """One run's reading of its recent actions (`loop.shape`)."""

    streak: deque[str] = field(default_factory=lambda: deque(maxlen=REPEAT_FAIL))
    recent: deque[tuple[str, str, str]] = field(
        default_factory=lambda: deque(maxlen=2 * max(CYCLE_PERIODS)))
    cycle_warned: tuple[tuple[str, str, str], ...] = ()
    fail_kind: str = ""
    fail_calls: set[str] = field(default_factory=set)
    fail_warned: bool = False
    results: dict[str, int] = field(default_factory=dict)
    warnings: int = 0   # warnings given this run — read by the review leg's triggers


def configure(loop) -> None:
    """This layer's run state, built empty before the first turn."""
    loop.shape = Shape()


def identical_streak(loop, action: dict) -> int:
    """How many times this exact action (narration aside) has now landed in a row.

    At `REPEAT_WARN` — the streak the run is warned at — it also files ONE `wrong_turn_detected`
    row: each action is schema-valid, yet the run has stopped moving. Filed at the onset only.
    """
    digest = _digest({k: v for k, v in action.items() if k != "say"})
    hashes = loop.shape.streak
    hashes.append(digest)
    streak = 0
    for h in reversed(hashes):
        if h != digest:
            break
        streak += 1
    if streak == REPEAT_WARN:
        wrongturn.record(loop.ctx, "action_repeat", turn=loop.ctx.turn, streak=streak,
                         detail=f"the same {action.get('kind')} action landed {streak} times "
                                "in a row — every one schema-valid, the run not moving")
    return streak


def _digest(value: object) -> str:
    """A stable fingerprint of one JSON-able value."""
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(text.encode("utf-8"), usedforsecurity=False).hexdigest()


def after(loop, action: dict, obs: dict) -> str:
    """Read one landed action and what came back; return the tail it earns ("" mostly).

    Called BEFORE the observation is recorded and rendered — which is what lets a same-result
    mark ride both. A HELD action never ran, so it reads as nothing here.
    """
    shape: Shape = loop.shape
    if is_hold(obs):
        return ""
    kind = str(action.get("kind") or "")
    call = _digest({k: v for k, v in action.items() if k not in _SIDE})
    full = format_observation(obs)
    _mark_same(loop, shape, kind, obs, full)
    tail = _cycle(loop, shape, kind, call, _digest(full))
    if is_failure(obs) and kind != "shell":
        tail += _failed(loop, shape, kind, call)
    else:
        shape.fail_kind, shape.fail_calls, shape.fail_warned = "", set(), False
    return tail


def _mark_same(loop, shape: Shape, kind: str, obs: dict, full: str) -> None:
    """Mark `obs` as a repeat of an earlier result the run still holds, or remember this one.

    The mark (`same_as_turn`) lands before the observation is recorded;
    `engine/observations/render.py` renders it as one line, and the record keeps the result.
    """
    if (kind not in STUB_KINDS or len(full) < SAME_MIN_CHARS or obs.get("not_executed")
            or obs.get("media")):
        return
    key = _digest(full)
    turn = int(loop.ctx.turn)
    earlier = shape.results.get(key)
    if earlier is not None and earlier != turn and any(
            full in str(m.get("content") or "") for m in reversed(loop.messages)):
        obs["same_as_turn"] = earlier
        obs["same_chars"] = len(full)
        return
    shape.results[key] = turn


def _cycle(loop, shape: Shape, kind: str, call: str, result: str) -> str:
    """The warning a cycle earns at its onset — the same steps with the SAME results twice.

    The results are part of the key: a poll that is making progress changes what it returns.
    """
    shape.recent.append((kind, call, result))
    found = next((p for p in CYCLE_PERIODS if len(shape.recent) >= 2 * p
                  and list(shape.recent)[-p:] == list(shape.recent)[-2 * p:-p]
                  and len({c for _, c, _ in list(shape.recent)[-p:]}) > 1), 0)
    if not found:
        shape.cycle_warned = ()
        return ""
    loop_steps = tuple(list(shape.recent)[-found:])
    if any(k in _WAITING for k, _, _ in loop_steps) or set(loop_steps) == set(shape.cycle_warned):
        return ""
    shape.cycle_warned = loop_steps
    shape.warnings += 1
    kinds = " → ".join(k for k, _, _ in loop_steps)
    wrongturn.record(loop.ctx, "action_cycle", turn=loop.ctx.turn, streak=found,
                     detail=f"a cycle of {found} actions ({kinds}) ran twice with the same "
                            "results — every action valid, the run not moving")
    return (f"\n[ENGINE WARNING: your last {2 * found} actions are one cycle of {found} "
            f"({kinds}) run twice, with the same results both times — the run is not moving. "
            "Do something different: change an argument, take another route, or go on with "
            "what you have.]")


def _failed(loop, shape: Shape, kind: str, call: str) -> str:
    """The note `VARIED_FAILS` different failing calls of one kind earn, once per streak."""
    if kind != shape.fail_kind:
        shape.fail_kind, shape.fail_calls, shape.fail_warned = kind, set(), False
    shape.fail_calls.add(call)
    if len(shape.fail_calls) < VARIED_FAILS or shape.fail_warned:
        return ""
    shape.fail_warned = True
    shape.warnings += 1
    wrongturn.record(loop.ctx, "varied_failures", turn=loop.ctx.turn,
                     streak=len(shape.fail_calls),
                     detail=f"{len(shape.fail_calls)} different {kind} calls failed in a row")
    return (f"\n[ENGINE NOTE: {len(shape.fail_calls)} different {kind} calls have now failed "
            "in a row. Stop varying the call: read the last error in full and fix what it "
            "names, or take a different route.]")
