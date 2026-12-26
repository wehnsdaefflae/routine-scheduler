"""The assist RUNTIME: what fires at each moment, and how its line reaches the run.

`library/assists.py` says what an assist IS, `predicates.py` holds the checks, `points.py` decides
who fires. `pre-action` HOLDS the action and `pre-finish` defers the finish, a turn each; every
other moment is free. An assist fires at most once per guard scope (`engine/loop/guardscope.py`) —
twice on one situation livelocks a stubborn model — and at most one finish is deferred across all
of them. A resumed leg rebuilds both guards from its transcript, so every event carrying an
assist's line NAMES it (`assists`). One that PERFORMS an action is only queued here
(`AssistState.due`): the turn boundary runs it, after the reply's own actions
(`engine/actions/perform.py`).
"""

from __future__ import annotations

from pathlib import Path

from rsched.engine.loop import enginenote
from rsched.engine.loop import hold as hold_seam
from rsched.engine.memory import notes
from rsched.library import assists as lib
from rsched.library.assists import Assist
from rsched.reminders import assist_stats
from rsched.runs.transcript import is_performed

from . import holdlabels, points
from .predicates import PREDICATES, Situation, satisfied
from .state import AssistState

#: This layer's name in the shared hold ledger — its own budget, apart from the reminders'.
SOURCE = "rule"


def configure(loop) -> None:
    """This layer's run state. The rules the routine HOLDS are read ONCE: a library revision
    lands at the next run, a mid-run bind or unbind through `rules_bound` / `rules_unbound`.
    """
    loop.assists = AssistState(declared=_declared(loop, list(loop.ctx.routine.rules or [])))


def rebuild(loop, events: list[dict]) -> None:
    """Re-seed the guards, the undo points and the owed labels from the events inside the guard
    scope: `assists` names fired lines, a finish observation marked `assist` is this layer's
    deferral, `undo_point` names a repo found clean.
    """
    state = loop.assists
    state.fired, state.undo_points, state.finish_deferred = set(), set(), False
    state.due, state.performed = [], 0
    state.owed = holdlabels.owed_from(events)
    for ev in events:
        if ev.get("type") not in ("observation", "user_injection"):
            continue
        payload = ev.get("payload") or {}
        state.fired.update(str(k) for k in payload.get("assists") or [])
        if payload.get("kind") == "finish" and payload.get("assist"):
            state.finish_deferred = True
        state.performed += is_performed(payload)
        if payload.get("undo_point"):
            state.undo_points.add(Path(str(payload["undo_point"])))


def _declared(loop, rules: list[str]) -> list[Assist]:
    """The assists these rules declare; none when the library cannot be read."""
    try:
        return lib.for_rules(loop.ctx.server.rules_home, rules)
    except OSError:
        return []


def rules_bound(loop, slugs: list[str]) -> None:
    """Rules bound mid-run bring their assists: an assist is part of the rule."""
    state = loop.assists
    loaded = {a.rule for a in state.declared}
    state.declared = [*state.declared, *_declared(loop, [s for s in slugs if s not in loaded])]


def rules_unbound(loop, slugs: list[str]) -> None:
    """Rules unbound mid-run take their assists with them, or the rule would still govern."""
    state = loop.assists
    state.declared = [a for a in state.declared if a.rule not in slugs]
    state.due = [a for a in state.due if a.rule not in slugs]


def _fires(loop, assist: Assist, situation: Situation) -> bool:
    """Should this assist fire now? Marks and tallies it when yes — once per guard scope — and
    queues the action of one that performs one.
    """
    state = loop.assists
    performs = assist.payload == "action"
    if (assist.key in state.fired or (performs and not state.room_to_perform())
            or not satisfied(assist, situation)):
        return False
    state.fired.add(assist.key)
    if performs:
        state.due.append(assist)
    assist_stats.record_fire(loop.ctx.routine.dir, assist)
    return True


def _matching(loop, moment: str, situation: Situation) -> list[Assist]:
    """The assists whose LINE is due at this moment, decided by the one hook-point evaluator. One
    that performs an action is queued instead: its line arrives with the action's result.
    """
    fired = points.firing(points.for_moment(moment),
                          [a for a in loop.assists.declared if a.moment == moment],
                          lambda a: _fires(loop, a, situation), payload=lambda a: a.payload)
    return [a for a in fired if a.payload != "action"]


def _note(loop, moment: str, situation: Situation) -> None:
    """Append what fires as ENGINE NOTEs: append only, since the prompt is a caching contract."""
    for assist in _matching(loop, moment, situation):
        enginenote.append(loop, rendered_line(assist), assists=[assist.key])


def rendered_line(assist: Assist) -> str:
    """One line, one shape, every moment: what fired and where the full rule lives."""
    describes = PREDICATES[assist.predicate].describes
    return (f"[RULE {assist.rule} — {describes}] {assist.line} "
            f"(the full rule: read_rule name={assist.rule})")


def hold(loop, action: dict, rendered: str) -> dict | None:
    """This layer's answer for the shared pre-execution seam (`engine/loop/hold.py`).

    The action is already emitted, so stopping it is the only way the line can still matter.
    Re-emitting it runs it: assistance informs, only capability checks gate.
    """
    if hold_seam.held_before(loop, SOURCE, rendered):
        return None
    fired = _matching(loop, "pre-action", Situation(loop=loop, action=action))
    if not fired:
        return None
    hold_seam.mark_held(loop, SOURCE, rendered)
    owed = loop.assists.owed
    for a in fired:     # one hold, one label owed (`holdlabels.py`)
        owed[a.key] = owed.get(a.key, 0) + 1
    return {"kind": "assist_hold", "action": rendered,
            "lines": [rendered_line(a) for a in fired],
            "assists": [a.key for a in fired]}


def at_observation(loop, action: dict, obs: dict) -> list[Assist]:
    """The observation-moment assists that fire on this result — asked BEFORE it is recorded,
    so the record can name them (`recorded`). Costs no turn.
    """
    return _matching(loop, "observation", Situation(loop=loop, action=action, obs=obs))


def tail(fired: list[Assist]) -> str:
    """The tail appended to an observation — "" when nothing fired."""
    return ("\n" + "\n".join(rendered_line(a) for a in fired)) if fired else ""


def recorded(loop, payload: dict, fired: list[Assist]) -> dict:
    """The observation as the transcript keeps it, plus what `rebuild` needs: `assists` gains
    the observation-moment assists that fired, `undo_point` a repo the pre-action check found
    clean. The payload itself when there is nothing to name.
    """
    marks: dict = {}
    if fired:
        marks["assists"] = [*(payload.get("assists") or []), *(a.key for a in fired)]
    if loop.assists.undo_found is not None:
        marks["undo_point"] = str(loop.assists.undo_found)
        loop.assists.undo_found = None
    return {**payload, **marks} if marks else payload


def at_boundary(loop) -> None:
    """Turn-boundary assists, as ENGINE NOTEs.

    The `user_replies` watermark advances here whatever fired, so a predicate reads the edge
    since the LAST boundary. The leg's first boundary only seeds it: what the user said before
    that is the leg's task, not an intervention in it.
    """
    replies = loop.ctx.user_replies
    if loop.assists.user_replies is None:
        loop.assists.user_replies = replies
    _note(loop, "boundary", Situation(loop=loop))
    loop.assists.user_replies = replies


def at_child_exit(loop, child_row: dict) -> None:
    """Child-exit assists, as ENGINE NOTEs. Called AFTER the hand-back is appended, so the note
    comments on something the model can see.
    """
    _note(loop, "child-exit", Situation(loop=loop, child=child_row))


def at_spawn(loop, start_row: dict) -> None:
    """Spawn assists, as ENGINE NOTEs, once the start row is in the prompt: the end of a child's
    life at which it can still be killed and re-briefed.
    """
    _note(loop, "spawn", Situation(loop=loop, child=start_row))


def at_run_end(loop, ending: dict) -> None:
    """Run-end assists, appended to `state/notes.md`, whose tail the NEXT run's digest renders:
    no model is left to tell. Called before the autocommit, so the note is committed with the
    run that learned it. Never raises — the run is already over.
    """
    for assist in _matching(loop, "run-end", Situation(loop=loop, ending=ending)):
        notes.append_line(loop.ctx, rendered_line(assist), source="hook run-end")


def at_finish(loop, action: dict) -> tuple[str, list[str]] | None:
    """The pre-finish rung: the deferral message and the keys of the assists behind it, or
    None to let the finish stand. The keys ride the finish gate's record, for `rebuild`.
    """
    if loop.assists.finish_deferred:
        return None
    fired = _matching(loop, "pre-finish", Situation(loop=loop, action=action))
    if not fired:
        return None
    loop.assists.finish_deferred = True
    lines = "\n".join(rendered_line(a) for a in fired)
    message = ("OBSERVATION (finish deferred): a general rule you practise applies to how this "
               f"run ends.\n{lines}\nAct on it and finish again — this is asked once per run "
               "(once per reply, in a conversation), so the next finish stands either way.")
    return message, [a.key for a in fired]
