"""The finish gate — may this run END? It walks the ladder of guards over an authored finish.

`check_finish` asks each rung of `rungs.RUNGS` in order. The first that objects sets the finish
aside for ONE turn with its own teaching message; none force-finishes, because the engine never
ends a run the model could have ended itself. A finish no rung objects to STANDS: its accounting
is recorded and the run is closed out. Every import is at module scope and must stay there (a
lazy import resolves fresh from disk, mid-run).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rsched.core.ids import now_iso
from rsched.engine.actions import finishfields
from rsched.engine.goals import goals
from rsched.runs import finishline, retirement

from . import accounting, reviseleg, rungs
from .rungs import Finish

if TYPE_CHECKING:
    from rsched.engine.loop.run_context import RunContext


def check_finish(loop: Any, action: dict, ctx: RunContext) -> str | None:
    """May this run END? The run status when the finish stands; None when a rung set it aside
    for one turn and the loop goes round again.
    """
    finish = Finish(loop, ctx, action)
    for rung in rungs.RUNGS:
        if not rungs.eligible(loop, ctx, rung.key):
            continue
        deferral = rung.ask(finish)
        if deferral is None:
            continue
        message, keys = deferral
        _defer(loop, ctx, message, **keys)
        if rung.after is not None:
            rung.after(loop)
        return None
    return _stand(finish)


def _defer(loop: Any, ctx: RunContext, message: str, **keys: Any) -> None:
    """Set this finish aside for one turn — the shape every rung shares.

    The observation records the rung's keys AND the message, because a resumed leg replays the
    stored message verbatim as what the model read.
    """
    ctx.transcript.event("observation", {"kind": "finish", "rejected": True, **keys,
                                         "message": message}, turn=ctx.turn)
    loop.messages.append({"role": "user", "content": message})
    ctx.write_status()


def _stand(finish: Finish) -> str:
    """The finish STANDS: record what it accounted for, then close the run out.

    Depth 0 only, and best-effort: a store write never fails a finished run.
    """
    loop, ctx, action = finish.loop, finish.ctx, finish.action
    owed, verdicts, disputes = finish.owed, finish.verdicts, finish.disputes
    loop.final_summary = action["summary"]
    # The declared stages this run never entered: a NOTICE, not a rung — skipping a stage is
    # often the right call. A revise leg enters no stage by design.
    if ctx.depth == 0 and not reviseleg.active(loop):
        coverage = ctx.stage_coverage()
        if coverage["skipped"]:
            ctx.transcript.event("stages_skipped", {**coverage, "run_id": ctx.run_id})
    # The accounting lands in the run's status, the finish line and one `stopping_update`.
    if ctx.depth == 0 and verdicts:
        ctx.accounting = [str(e) for e in action.get("accounting") or []]
        newly: list[str] = []
        if outcome_verdicts := {i: v for i, v in verdicts.items() if i.startswith("g")}:
            try:
                newly = finishline.record(ctx.routine.dir, outcome_verdicts, run_id=ctx.run_id,
                                          now=now_iso(), disputes=disputes)
            except OSError as exc:
                ctx.transcript.event("error", {"where": "finishline.record",
                                               "error": str(exc)})
        # only the goal lines this finish OWED are stamped; the ledger rides the event, which
        # is what a later leg replays the goals from
        owed_ids = {x["id"] for x in owed[0]} if owed is not None else set()
        stamped = goals.stamp(ctx.goals, {i: v for i, v in verdicts.items() if i in owed_ids
                                          and i.startswith("b")}, disputes=disputes,
                             waits=accounting.waits(action.get("accounting")))
        ctx.transcript.event("stopping_update",
                             {"met": newly, "judged": {i: v for i, (v, _n) in verdicts.items()},
                              "run_id": ctx.run_id,
                              **({"disputed": sorted(disputes)} if disputes else {}),
                              **({"goals": ctx.goals} if stamped else {})})
        if newly:
            retirement.maybe_propose_retirement(ctx)
    if ctx.depth == 0:   # what the run marks for the operator, beside its accounting
        ctx.attention = finishfields.normalize(action.get("attention"))
    return loop._finish_run(action["status"], action["summary"], authored=True,
                            reply_to=action.get("reply_to"),
                            final=action["final"] if finish.conversation
                            and isinstance(action.get("final"), bool) else None)


def rebuild(loop: Any, events: list[dict]) -> None:
    """Re-seed the once-per-scope state from the deferrals recorded inside the guard scope
    (engine/loop/guardscope.py), so a resumed leg does not re-argue a line already objected to
    (`claims_unsupported`, on a deferred finish or a goal check) or ask for the recipe verdict
    twice.
    """
    loop._challenged = set()
    loop._recipe_asked = False
    for ev in events:
        payload = ev.get("payload") or {}
        if ev.get("type") == "observation" and payload.get("kind") in ("finish", "goal"):
            loop._challenged.update(str(i) for i in payload.get("claims_unsupported") or [])
            loop._recipe_asked = loop._recipe_asked or bool(payload.get("recipe_verdict"))
