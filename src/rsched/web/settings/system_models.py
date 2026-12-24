"""The instance-wide model choices that read from the catalog: the SYSTEM model (the
scheduler's own helper calls), the fleet-wide defaults for the TOOL_CALL and UNCENSORED roles,
and the context-compaction model.

Split out of `endpoints.py`, which stores transports and the catalog — these are
single-name pointers INTO the catalog, saved by their own routes.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.config import EFFORT_LEVELS
from rsched.config.common import reload_into, server_of, update_config

router = APIRouter(tags=["system-models"])


class SystemModelBody(BaseModel):
    name: str   # a catalog model name


class SystemEffortBody(SystemModelBody):
    effort: str = ""   # one of EFFORT_LEVELS; blank = the provider's default


@router.put("/settings/system-model")
def set_system_model(request: Request, body: SystemEffortBody) -> dict:
    """Set the ONE fallback model for machine work that isn't a routine yet — workflow
    generation/suggestion and the new-routine clarify flow. Setting it is what makes the
    instance 'llm_ready'; routines otherwise pick their own (also by catalog name).
    """
    s = server_of(request)
    if body.name not in s.models:
        raise HTTPException(400, f"unknown model {body.name!r} — add it to the catalog first")
    if body.effort and body.effort not in EFFORT_LEVELS:
        raise HTTPException(400, f"effort must be one of {EFFORT_LEVELS} (or blank)")

    def mutate(raw: dict) -> None:
        raw.update(system_model=body.name)
        raw.pop("system_effort", None)
        if body.effort:
            raw["system_effort"] = body.effort

    path = update_config(request, mutate)
    reload_into(request, path, "system_model", "system_effort")
    return {"ok": True, "system_model": s.system_model or None,
            "system_effort": s.system_effort or None}


@router.put("/settings/tool-call-model")
def set_tool_call_model(request: Request, body: SystemEffortBody) -> dict:
    """Set the fleet-wide default for the TOOL_CALL role (D230) — the cheap half of every
    routine's work (the `llm` action, a `role_swap: cheap` turn, the claim verifier's second
    opinion). An empty name clears it, and an unset default falls through to the system model
    exactly as before, which is how it ships: a routine's own `models.tool_call` always wins.
    """
    s = server_of(request)
    if body.name and body.name not in s.models:
        raise HTTPException(400, f"unknown model {body.name!r} — add it to the catalog first")
    if body.effort and body.effort not in EFFORT_LEVELS:
        raise HTTPException(400, f"effort must be one of {EFFORT_LEVELS} (or blank)")

    def mutate(raw: dict) -> None:
        raw.update(system_tool_call_model=body.name)
        raw.pop("system_tool_call_effort", None)
        if body.name and body.effort:
            raw["system_tool_call_effort"] = body.effort

    path = update_config(request, mutate)
    reload_into(request, path, "system_tool_call_model", "system_tool_call_effort")
    return {"ok": True, "system_tool_call_model": s.system_tool_call_model or None,
            "system_tool_call_effort": s.system_tool_call_effort or None}


@router.put("/settings/compaction-model")
def set_compaction_model(request: Request, body: SystemEffortBody) -> dict:
    """Choose background archival only, and how hard it reasons; an empty name restores
    Automatic routing (which uses the tool-call role's own model and effort).
    """
    s = server_of(request)
    if body.name and body.name not in s.models:
        raise HTTPException(400, f"unknown model {body.name!r} — add it to the catalog first")
    if body.effort and body.effort not in EFFORT_LEVELS:
        raise HTTPException(400, f"effort must be one of {EFFORT_LEVELS} (or blank)")

    def mutate(raw: dict) -> None:
        raw.update(compaction_model=body.name)
        raw.pop("compaction_effort", None)
        if body.name and body.effort:
            raw["compaction_effort"] = body.effort

    path = update_config(request, mutate)
    reload_into(request, path, "compaction_model", "compaction_effort")
    return {"ok": True, "compaction_model": s.compaction_model or None,
            "compaction_effort": s.compaction_effort or None}


@router.put("/settings/uncensored-model")
def set_uncensored_model(request: Request, body: SystemEffortBody) -> dict:
    """Set the fleet-wide default for the UNCENSORED role — where a classifier refusal is
    referred for every routine that names no uncensored model of its own. An empty name clears
    it: those routines then refer nothing. A routine's own `models.uncensored` (or `off`) wins.
    """
    s = server_of(request)
    if body.name and body.name not in s.models:
        raise HTTPException(400, f"unknown model {body.name!r} — add it to the catalog first")
    if body.effort and body.effort not in EFFORT_LEVELS:
        raise HTTPException(400, f"effort must be one of {EFFORT_LEVELS} (or blank)")

    def mutate(raw: dict) -> None:
        raw.update(system_uncensored_model=body.name)
        raw.pop("system_uncensored_effort", None)
        if body.name and body.effort:
            raw["system_uncensored_effort"] = body.effort

    path = update_config(request, mutate)
    reload_into(request, path, "system_uncensored_model", "system_uncensored_effort")
    return {"ok": True, "system_uncensored_model": s.system_uncensored_model or None,
            "system_uncensored_effort": s.system_uncensored_effort or None}
