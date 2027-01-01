"""The proposal queue's routes: list what runs proposed, carry one out, discard one.

A run never writes config, so what it proposes crosses into the config-writing half here, on the
operator's click. The record is dropped only once its proposal was carried out: one that fails
stays on the page with the reason. A run's revision of its OWN recipe is approved on a route of
its own (`recipe_revision`), because that resumes the run.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.engine.actions.create_routine import revise
from rsched.library import drift
from rsched.messages import pending
from rsched.readmodels import owed_work
from rsched.readmodels.decisions.catalog import open_proposals
from rsched.runs import retirement
from rsched.web.routines.lookup import server_of

from . import creations, goal_reached, owed, recipe_revision
from .records import standing

router = APIRouter(tags=["pending"])


class Discard(BaseModel):
    reason: str = ""


@router.get("/pending-creations")
def list_pending(request: Request) -> list[dict]:
    """Everything proposed and not yet decided, oldest first. A recipe-revision row also says
    whether approving it would be refused, so its card never offers that click.
    """
    server = server_of(request)
    runner = request.app.state.runner
    return [recipe_revision.with_revise_state(server, rec, runner)
            for rec in open_proposals(server)]


@router.post("/pending-creations/{pid}/materialize")
def materialize(request: Request, pid: str, body: owed.Choice | None = None) -> dict:
    """Carry the proposal out, then drop its record and tell the routine that proposed it."""
    server = server_of(request)
    rec = standing(server, pid)
    try:
        with pending.materializing(pid):
            out = _carry_out(request, rec, body)
    except pending.AlreadyMaterializingError as exc:
        # Creating a routine can outlast the browser's patience, so the button looks dead while
        # the build still runs; a second click would build the same proposal twice.
        raise HTTPException(409, "this proposal is already being created — it takes a minute, "
                                 "and the page updates itself when it is done") from exc
    except ValueError as exc:   # the proposal is wrong, not the click
        raise HTTPException(400, str(exc)) from exc
    # A new routine or a lane change moves the fire table, and its first fire may be due before
    # the next periodic rescan.
    request.app.state.scheduler.rescan()
    pending.drop(server.routines_home, pid)
    told = pending.notify_proposer(server, rec, "approved and materialized")
    return {"ok": True, "id": pid, "notified": told, **out}


def _carry_out(request: Request, rec: dict, choice: owed.Choice | None) -> dict:
    """What this proposal's kind asks for. `choice` is read by the kinds that offer one."""
    server = server_of(request)
    fields = rec.get("fields") or {}
    match rec.get("kind"):
        case "create_routine":
            return creations.create_routine(server, fields,
                                            proposer=str(rec.get("routine") or ""))
        case "manage_lane":
            return creations.change_lane(server, fields)
        case retirement.KIND:
            return goal_reached.confirm(request, rec)
        case revise.KIND:
            return recipe_revision.invite_target(server, rec)
        case owed_work.UNOWNED_KIND:
            return owed.decide_report(server, rec, choice)
        case owed_work.OWED_KIND:
            return owed.decide_obligation(server, rec, choice)
    raise HTTPException(400, f"unknown proposal kind {rec.get('kind')!r}")


@router.post("/pending-creations/{pid}/discard")
def discard(request: Request, pid: str, body: Discard) -> dict:
    """Throw the proposal away and tell the routine that proposed it, so its next run stops
    waiting. Two kinds need more than a dropped record: a library-drift card is a notice whose
    only answer is this one, so the gap is recorded as settled and not asked about again; a
    declined retirement puts the routine back on the schedule.
    """
    server = server_of(request)
    rec = standing(server, pid)
    reason = body.reason.strip()
    outcome = f"discarded ({reason})" if reason else "discarded"
    settled = ""
    reopened: list[str] = []
    if rec.get("kind") == "library-drift":
        settled = drift.settle(server.routines_home, rec, reason)
    elif rec.get("kind") == retirement.KIND:
        reopened = goal_reached.decline(request, rec)
    if reopened:
        outcome = (f"declined — the finish line is not reached, so {', '.join(reopened)} "
                   "were reopened and the routine is scheduled again")
    pending.drop(server.routines_home, pid)
    return {"ok": True, "id": pid, "reopened": reopened, "settled": settled,
            "notified": pending.notify_proposer(server, rec, outcome)}
