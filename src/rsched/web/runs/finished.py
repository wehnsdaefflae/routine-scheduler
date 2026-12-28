"""What can be done with a run that has ended: resume it, rewind it to a turn and resume from
there, or undo what it committed. A live run is a 409 on each.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.config import RoutineConfig, load_routine
from rsched.runs import isolation, undo
from rsched.runs.rewind import rewind_transcript

from .lookup import find_run, owner_dir, require_terminal

router = APIRouter(tags=["run-control"])


def _config(run_dir: Path, slug: str) -> RoutineConfig:
    cfg, _ = load_routine(owner_dir(run_dir))
    if cfg is None:
        raise HTTPException(404, f"routine {slug!r} not found")
    return cfg


@router.post("/runs/{run_id}/resume-run")
async def resume_run(request: Request, run_id: str) -> dict:
    """Continue the run in place, from its own transcript and with a fresh budget window. Not
    `/resume`, which lifts a pause.
    """
    slug, run_dir = find_run(request, run_id)
    require_terminal(run_dir, "resumes")
    cfg = _config(run_dir, slug)
    runner = request.app.state.runner
    rid = await runner.resume(cfg, run_dir.name, reason="user")
    if not rid:
        why = runner.resume_blocker(cfg, run_dir.name) or "the run could not be started"
        raise HTTPException(409, f"could not resume: {why}")
    return {"ok": True, "run_id": rid}


class Rewind(BaseModel):
    turn: int   # the last turn to keep


@router.post("/runs/{run_id}/rewind")
async def rewind_run(request: Request, run_id: str, body: Rewind) -> dict:
    """Cut the transcript after `turn`, archiving the tail, and resume from there."""
    slug, run_dir = find_run(request, run_id)
    require_terminal(run_dir, "rewinds")
    cfg = _config(run_dir, slug)          # before the cut: a run nobody can resume keeps its tail
    if why := isolation.refusal(request.app.state.server, cfg):
        raise HTTPException(409, f"nothing was cut — {why}")
    info = rewind_transcript(run_dir, body.turn)
    if info is None:
        raise HTTPException(400,
                            f"cannot rewind to turn {body.turn} — no such turn, or it is already "
                            "the last turn (nothing to drop)")
    rid = await request.app.state.runner.resume(cfg, run_dir.name, reason="user")
    if not rid:
        raise HTTPException(409, "rewound, but could not resume (already running or draining)")
    return {"ok": True, "run_id": rid, **info}


@router.get("/runs/{run_id}/undo")
def undo_plan(request: Request, run_id: str) -> dict:
    """What an undo would revert, or why it would be refused. Read-only: the page asks before it
    offers the control, so a refusal is a sentence rather than a dead button.
    """
    _, run_dir = find_run(request, run_id)
    return undo.plan(owner_dir(run_dir), run_id).as_dict()


@router.post("/runs/{run_id}/undo")
def undo_run(request: Request, run_id: str) -> dict:
    """Revert the run's own commits, within the bounds `runs/undo.py` sets. A live run has
    committed nothing yet.
    """
    _, run_dir = find_run(request, run_id)
    require_terminal(run_dir, "undo")
    out = undo.undo(owner_dir(run_dir), run_id)
    if not out.get("ok"):
        raise HTTPException(409, out.get("why") or "the undo was refused")
    return out
