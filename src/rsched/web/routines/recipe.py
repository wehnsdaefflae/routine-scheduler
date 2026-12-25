"""A routine's RECIPE as the console reads it: its tree, its phase graph, how its versions have
run, and the one-click revert of a change. The files themselves are read and edited through
`files.py`.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.library import recipe_versions, stages
from rsched.measures.run_health import routine_health
from rsched.readmodels.run_view.phases import phase_graph

from .busy import queue_or_apply
from .lookup import routine_info, server_of

router = APIRouter(tags=["routines"])


@router.get("/routines/{slug}/health")
def recipe_health(request: Request, slug: str) -> dict:
    """How runs went per recipe version, whether the newest change regressed them, and the same
    judgement over the last two run windows, where a shared library revision shows. It only
    flags: reverting is the user's explicit POST below.
    """
    info = routine_info(request, slug)
    return routine_health(server_of(request), info.cfg.dir, slug)


class RevertBody(BaseModel):
    commit: str


@router.post("/routines/{slug}/recipe/revert")
def revert_recipe(request: Request, slug: str, body: RevertBody) -> dict:
    """Restore main.md, stages/ and tuning.yaml to their state just before `commit`; config and
    state files are never touched. Queued while a run is active.
    """
    info = routine_info(request, slug)

    def _apply() -> dict:
        try:
            result = recipe_versions.revert_recipe(
                info.cfg.dir, body.commit, routines_home=server_of(request).routines_home)
        except recipe_versions.RecipeError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True, **result}

    return queue_or_apply(request, info, "recipe_revert", {"commit": body.commit}, _apply)


@router.get("/routines/{slug}/phasegraph")
def phasegraph(request: Request, slug: str) -> dict:
    """The stage modules in main.md's order, and the phase the latest run is in. Transitions
    arrive over the run tail's `state` events.
    """
    return phase_graph(routine_info(request, slug).cfg.dir)


@router.get("/routines/{slug}/recipe")
def recipe(request: Request, slug: str) -> dict:
    """main.md and the stage modules, in Run-flow order, each with its heading outline."""
    return stages.recipe_tree(routine_info(request, slug).cfg.dir)
