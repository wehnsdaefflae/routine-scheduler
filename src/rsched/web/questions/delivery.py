"""The two exits of an UNDELIVERED answer, one no run will read by itself: `deliver` starts one run
that reads it, `settle` archives it without a run.

Both refuse an answer that has a reader (`readmodels/decisions/prospects`), naming it. A HELD
answer (`answerfile.HELD`) is undelivered by definition; delivering releases it for the run.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import State

from rsched.config import RoutineConfig, load_routine
from rsched.messages import answerfile, questions
from rsched.readmodels.decisions.catalog import find_question, record_dir
from rsched.readmodels.decisions.prospects import annotate
from rsched.runs import registry

from .records import announce

router = APIRouter()


@router.post("/questions/{qid}/deliver")
async def deliver(request: Request, qid: str) -> dict:
    """Start one run that reads the answer. A hold is lifted BEFORE the run boots, or it would
    skip the answer, and put back when no run started.
    """
    match, routine_dir = await run_in_threadpool(_undelivered, request, qid)
    if match.get("background"):
        raise HTTPException(409, "a finished background task cannot be resumed — settle it")
    cfg, _ = load_routine(routine_dir)
    if cfg is None:
        raise HTTPException(409, f"{match['routine']} has no loadable config — settle it")
    why = answerfile.held(answerfile.read(routine_dir, qid))
    if why:
        answerfile.release(routine_dir, qid)
    try:
        return await _start_reader(request.app.state, match, cfg)
    except HTTPException:
        if why:
            answerfile.update(routine_dir, qid, {answerfile.HELD: why})
        raise


@router.post("/questions/{qid}/settle")
def settle(request: Request, qid: str) -> dict:
    """Archive the ask and its answer the way a run's consumption does, with no run."""
    match, routine_dir = _undelivered(request, qid)
    if not questions.settle(routine_dir, qid):
        raise HTTPException(409, f"{qid}'s answer was consumed meanwhile")
    announce(request, qid, match["routine"])
    return {"ok": True, "routine": match["routine"], "settled": True}


def _undelivered(request: Request, qid: str) -> tuple[dict, Path]:
    """(record, the asker's directory), refusing unless the answer waits with no reader."""
    state = request.app.state
    match = find_question(state.server, qid)
    if match is None:
        raise HTTPException(404, f"no open decision {qid}")
    routine_dir = record_dir(state.server, match)
    if not answerfile.path(routine_dir, qid).is_file():
        raise HTTPException(409, f"{qid} is not answered yet — answer it first")
    pick = annotate(state, [{**match, "answered": True}])[0].get("pickup") or {}
    if pick.get("state") != "never":
        raise HTTPException(409, f"{qid} already has a reader ({pick.get('state', 'unknown')})"
                                 " — it is read without this")
    return match, routine_dir


async def _start_reader(state: State, match: dict, cfg: RoutineConfig) -> dict:
    """Start the one run that reads the answer, or raise naming why none could start."""
    if match.get("conversation"):
        if await state.runner.resume_terminal(cfg, reason="converse"):
            return {"ok": True, "routine": match["routine"], "resumed": True}
        raise HTTPException(409, "the conversation could not be resumed — open it and write to it")
    info = registry.info(state.server, state.server.routines_home, cfg.slug)
    if info is None or not info.fireable:
        raise HTTPException(409, f"{cfg.slug} is off or retired — switch it on, or settle this")
    run_id = await state.runner.fire(info.cfg, reason="manual")
    if run_id is None:
        raise HTTPException(409, f"{cfg.slug} refused to start — see its page")
    return {"ok": True, "routine": cfg.slug, "run_id": run_id}
