"""The HOOK POINTS: every moment in a run's life at which a hook can fire, and the one evaluator.

A point is a MOMENT — not a trigger (what makes a hook fire) and not a delivery (when it arrives).
Its row says what a hook there may DO, how that reaches the model, who fires there and from which
engine seam. `firing` decides which candidates fire and nothing else: wording, delivery and
once-only budgets stay with the mechanism, so no layer can spend another's.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Literal

#: What a hook may DO at a point: `remind` and `note` say something, `hold` stops the action, and
#: `action` PERFORMS one of the engine's own actions with no model turn (`actions/perform.py`).
Payload = Literal["remind", "note", "hold", "action"]

#: How a payload reaches the model. `held_turn` — the model decides again — costs a turn and is
#: the only one that can change what runs; the others are free: the observation the run was
#: getting anyway, a note at a turn boundary, a section of the next prompt.
Carrier = Literal["observation_tail", "engine_note", "held_turn", "prompt_section"]

#: What can fire at a point. `guard` is the engine's own: the finish gate's ladder
#: (`engine/finish/rungs.py`).
Mechanism = Literal["reminder", "rule", "report", "injection", "runtree", "guard"]


@dataclass(frozen=True)
class Point:
    """One hook point. `site` names the engine seam that fires it — the one place to look."""

    about: str
    payloads: tuple[Payload, ...]
    carrier: Carrier
    fires: tuple[Mechanism, ...]
    site: str


#: name -> point, ordered as a turn runs, then the run tree, then the run's own end.
POINTS: dict[str, Point] = {
    "run-start": Point(
        "the run's first turn has run and its observation is being recorded",
        ("note", "remind", "action"), "observation_tail", ("reminder",),
        "engine/reminders/layer.py::at_observation (trigger kind `turn:first`)"),
    "pre-action": Point(
        "an action has been chosen and has NOT run", ("hold",), "held_turn",
        ("reminder", "rule"), "engine/loop/hold.py"),
    "post-action": Point(
        "the action ran and its observation is about to be recorded",
        ("remind", "action"), "observation_tail", ("reminder", "rule"),
        "engine/loop/loop.py::_observe (assist.at_observation, reminders.at_observation)"),
    "turn-boundary": Point(
        "the turn ended and the next prompt is being assembled",
        ("note", "remind", "action"), "engine_note", ("rule", "injection", "runtree"),
        "engine/loop/loop.py (assist.at_boundary, feeds.drain_injections)"),
    "pre-finalize": Point(
        "a finish was emitted and has not been accepted", ("remind",), "held_turn",
        ("reminder", "rule", "guard"),
        "engine/finish/rungs.py (the gate's ladder, assist.at_finish) "
        "+ engine/loop/loop.py::_finish (reminders.at_finish)"),
    "question": Point(
        "the run asked a person something", ("remind", "action"), "observation_tail",
        ("reminder",), "engine/reminders/layer.py (trigger kind `turn:question`)"),
    "answer": Point(
        "a person's reply reached the run", ("remind", "action"), "observation_tail",
        ("reminder",), "engine/reminders/layer.py (trigger kind `turn:answer`)"),
    "error": Point(
        "an observation came back reporting failure", ("remind", "action"), "observation_tail",
        ("reminder",), "engine/reminders/layer.py (trigger kind `turn:error`)"),
    "spawn": Point(
        "a child run was started", ("note", "remind", "action"), "engine_note", ("rule",),
        "engine/loop/feeds.py::announce_started_children (assist.at_spawn)"),
    "child-exit": Point(
        "a child run finished and its hand-back landed", ("note", "remind", "action"),
        "engine_note", ("rule",),
        "engine/loop/feeds.py::announce_finished_children (assist.at_child_exit)"),
    # The last two reach the NEXT leg: `state/notes.md` rides the next state digest. `restart`
    # alone is fired from OUTSIDE a run, by the daemon that is exiting.
    "run-end": Point(
        "the run is over and its result is written", ("note", "action"), "prompt_section",
        ("rule",), "engine/finish/closeout.py::finish_run (assist.at_run_end) → state/notes.md"),
    "restart": Point(
        "the daemon is restarting under a live run", ("note", "action"), "prompt_section",
        ("rule",),
        "engine/assists/restart_hook.py::at_daemon_exit (web/lifespan) "
        "→ state/notes.md"),
}

#: The points that can change what runs: `pre-action` PREVENTS an action, `pre-finalize` DEFERS a
#: finish. A third entry is a decision, not a refactor.
#: Every seam that HOLDS is held to this tuple, and every point name a seam passes to `allows`,
#: `firing`, `for_moment` or `for_trigger` to its table — at the call sites, since `allows` reads
#: an unknown point as inert so a stored hook from a newer build cannot be fatal
#: (`tests/policy/test_declared_vocabularies.py`).
HOLDING_POINTS = tuple(n for n, p in POINTS.items() if p.carrier == "held_turn")

#: The points at which a hook may PERFORM an action: exactly those that cannot change what runs.
#: A performed action reports and never vetoes; only a hold, which TELLS the model, stops one.
ACTION_POINTS = tuple(n for n, p in POINTS.items() if "action" in p.payloads)

#: assist moment -> point name: a rule's vocabulary (`library/assists.MOMENTS`) placed here.
ASSIST_MOMENTS = {"pre-action": "pre-action", "observation": "post-action",
                  "boundary": "turn-boundary", "pre-finish": "pre-finalize",
                  "child-exit": "child-exit", "spawn": "spawn", "run-end": "run-end",
                  "restart": "restart"}

#: reminder trigger kind -> point name. `prose` shares `result`'s point: the point says WHEN a
#: hook is tested, the kind says WHAT it watches, and the turn's words are read with its result.
TRIGGER_POINTS = {"action": "pre-action", "result": "post-action", "prose": "post-action",
                  "turn:first": "run-start", "turn:finish": "pre-finalize",
                  "turn:question": "question", "turn:answer": "answer",
                  "turn:error": "error"}


def for_moment(moment: str) -> str:
    """The point an assist moment fires at — "" for an unknown moment."""
    return ASSIST_MOMENTS.get(moment, "")


def for_trigger(kind: str) -> str:
    """The point a reminder trigger kind is tested at — "" for an unknown kind."""
    return TRIGGER_POINTS.get(kind, "")


def allows(name: str, payload: str) -> bool:
    """May a hook with this payload fire at this point? False for an unknown point: a stored
    hook from a newer build is inert, never fatal.
    """
    return name in POINTS and payload in POINTS[name].payloads


def firing[T](point: str, candidates: Iterable[T], fires: Callable[[T], bool], *,
              payload: Callable[[T], str]) -> list[T]:
    """The candidates that FIRE at `point`, in order.

    `payload` says what a candidate would do; one the point cannot carry never fires. `fires` is
    the caller's own decision, and one that RAISES did not fire: a hook layer live in every run
    must never be able to fail one.
    """
    out: list[T] = []
    for candidate in candidates:
        if not allows(point, payload(candidate)):
            continue
        try:
            if fires(candidate):
                out.append(candidate)
        except Exception:  # noqa: S112 — nothing to log TO; the mechanism's tally shows a dead one
            continue
    return out
