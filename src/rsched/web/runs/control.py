"""Steering a run that is going: pause, switch its model or deliberation, ask for supervision,
cancel one call, abort.

The web records an intent in the run's web-owned `control.json` (`live_signal.merge_control`)
and the engine, the only writer of everything else under a run, acts on it at the next turn
boundary. Two differ: a cancelled call is read while the call runs, and an abort is a signal.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.config import DELIBERATION_LEVELS, EFFORT_LEVELS
from rsched.core.ids import now_iso
from rsched.core.paths import read_json
from rsched.runs.registry import TERMINAL_STATES
from rsched.web.routines.live_signal import merge_control

from .abort import abort_with_fallback
from .lookup import find_run, require_active, run_state

router = APIRouter(tags=["run-control"])

#: The model roles a running engine switches (`engine/loop/switches.py`).
SWITCHABLE_ROLES = ("main", "tool_call", "uncensored")


@router.post("/runs/{run_id}/pause")
def pause(request: Request, run_id: str) -> dict:
    return _set_pause(request, run_id, True)


@router.post("/runs/{run_id}/resume")
def resume(request: Request, run_id: str) -> dict:
    """Lift a pause. Re-opening an ended run is `/resume-run`."""
    return _set_pause(request, run_id, False)


def _set_pause(request: Request, run_id: str, value: bool) -> dict:
    _, run_dir = find_run(request, run_id)
    state = run_state(run_dir)
    if state in TERMINAL_STATES:
        raise HTTPException(409, f"run is already {state}")
    merge_control(run_dir, {"pause": value, "ts": now_iso()})
    return {"ok": True, "pause": value}


class ModelSwitch(BaseModel):
    model: str = ""      # a catalog model name; blank leaves the role's model as it is
    effort: str = ""     # a reasoning level; blank leaves the role's effort as it is
    kind: str = "main"   # one of SWITCHABLE_ROLES


def _pending_switch(run_dir: Path) -> dict:
    """The switch the engine has not applied yet. A new one is folded into it, or the second of
    two quick switches of different roles would drop the first.
    """
    ctrl = read_json(run_dir / "control.json")
    pending = ctrl.get("switch_model") if isinstance(ctrl, dict) else None
    return dict(pending) if isinstance(pending, dict) else {}


@router.post("/runs/{run_id}/model")
def switch_model(request: Request, run_id: str, body: ModelSwitch) -> dict:
    """Switch one role's model, effort or both, for this run only. On an ended run the switch
    waits for its resume.
    """
    _, run_dir = find_run(request, run_id)
    if not (body.model or body.effort):
        raise HTTPException(400, "name a model, an effort, or both")
    if body.model and body.model not in request.app.state.server.models:
        raise HTTPException(400, f"unknown model {body.model!r} — add it to the catalog first")
    if body.effort and body.effort not in EFFORT_LEVELS:
        raise HTTPException(400, f"unknown effort {body.effort!r} (one of {EFFORT_LEVELS})")
    if body.kind not in SWITCHABLE_ROLES:
        raise HTTPException(400, f"kind must be {'|'.join(SWITCHABLE_ROLES)}")
    armed = run_state(run_dir) in TERMINAL_STATES
    switch = _pending_switch(run_dir)
    said = []
    if body.model:
        switch[body.kind] = body.model
        said.append(f"{body.kind} → {body.model}")
    if body.effort:
        switch[f"{body.kind}_effort"] = body.effort
        said.append(f"{body.kind} effort → {body.effort}")
    merge_control(run_dir, {"switch_model": {**switch, "ts": now_iso()}})
    return {"ok": True, "switch": "; ".join(said), "armed_for_resume": armed,
            "when": "at this run's resume" if armed else "at the next turn"}


class DeliberationSwitch(BaseModel):
    level: str   # one of DELIBERATION_LEVELS


@router.post("/runs/{run_id}/deliberation")
def switch_deliberation(request: Request, run_id: str, body: DeliberationSwitch) -> dict:
    """Change a live run's deliberation level, for this run only."""
    _, run_dir = find_run(request, run_id)
    if body.level not in DELIBERATION_LEVELS:
        raise HTTPException(400, f"unknown level {body.level!r} "
                                 f"(expected one of {DELIBERATION_LEVELS})")
    require_active(run_dir, "switch")
    merge_control(run_dir, {"set_deliberation": {"level": body.level, "ts": now_iso()}})
    return {"ok": True, "switch": f"deliberation → {body.level}"}


@router.post("/runs/{run_id}/supervise")
def supervise_now(request: Request, run_id: str) -> dict:
    """Ask a live run for one supervisory rung, taken in-process at its next turn boundary: a
    second run of the routine beside it would race its state.

    The routine need not have the ladder enabled. The ask is the authorization, and it is spent
    by being read.
    """
    _, run_dir = find_run(request, run_id)
    require_active(run_dir, "supervise")
    merge_control(run_dir, {"supervise_now": {"ts": now_iso()}})
    return {"ok": True, "supervise": "a rung runs at this run's next turn boundary"}


class ActionCancel(BaseModel):
    turn: int   # the turn whose util/script/shell call is to be stopped


@router.post("/runs/{run_id}/cancel-action")
def cancel_action(request: Request, run_id: str, body: ActionCancel) -> dict:
    """Stop the command running right now without ending the run; the engine polls for this while
    it waits on the command.

    The turn is required: a bare "cancel the current call" clicked as one call ends would stop
    the next. Naming its turn makes the intent expire by itself, so nothing clears it.
    """
    _, run_dir = find_run(request, run_id)
    if body.turn < 1:
        raise HTTPException(400, "turn must be the 1-based turn whose call to cancel")
    require_active(run_dir, "cancel")
    merge_control(run_dir, {"cancel_action": body.turn, "ts": now_iso()})
    return {"ok": True, "cancel_action": body.turn}


@router.post("/runs/{run_id}/abort")
async def abort(request: Request, run_id: str) -> dict:
    """End the run now."""
    _, run_dir = find_run(request, run_id)
    if not await abort_with_fallback(request.app.state.runner, run_id, run_dir,
                                     "aborted from the run page"):
        raise HTTPException(409, "no live process for this run")
    return {"ok": True}
