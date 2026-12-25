"""The instance's role models: which catalog model, at which effort, serves the scheduler's own
calls (`system`), context archival (`compaction`) and every routine that names no `tool_call`
or `uncensored` model of its own. Each is a pointer INTO the catalog, so a save names a model
the catalog holds; blank clears it, except the system model, without which nothing can run.
"""

from __future__ import annotations

from typing import NamedTuple

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.config import EFFORT_LEVELS, ServerConfig
from rsched.config.store import reload_into, update_config

router = APIRouter()


class RoleModel(NamedTuple):
    """The two `ServerConfig` fields one role is saved in."""

    model: str
    effort: str


SYSTEM = RoleModel("system_model", "system_effort")
TOOL_CALL = RoleModel("system_tool_call_model", "system_tool_call_effort")
UNCENSORED = RoleModel("system_uncensored_model", "system_uncensored_effort")
COMPACTION = RoleModel("compaction_model", "compaction_effort")
ROLE_MODELS = (SYSTEM, TOOL_CALL, UNCENSORED, COMPACTION)


def _view(server: ServerConfig, role: RoleModel) -> dict:
    return {field: getattr(server, field) or None for field in role}


def role_models_view(server: ServerConfig) -> dict:
    """Every role's model and effort (None when unset), and the efforts there are to choose."""
    return {**{field: value for role in ROLE_MODELS
               for field, value in _view(server, role).items()},
            "effort_levels": list(EFFORT_LEVELS)}


class RoleModelBody(BaseModel):
    name: str          # a catalog model name
    effort: str = ""   # one of EFFORT_LEVELS; blank = the provider's default


def _save(request: Request, role: RoleModel, body: RoleModelBody, *,
          clearable: bool = True) -> dict:
    """Point `role` at a catalog model. The effort belongs to the model, so clearing the model
    drops it too.
    """
    server = request.app.state.server
    if (body.name or not clearable) and body.name not in server.models:
        raise HTTPException(400, f"unknown model {body.name!r} — add it to the catalog first")
    if body.effort and body.effort not in EFFORT_LEVELS:
        raise HTTPException(400, f"effort must be one of {EFFORT_LEVELS} (or blank)")

    def mutate(raw: dict) -> None:
        raw[role.model] = body.name
        raw.pop(role.effort, None)
        if body.name and body.effort:
            raw[role.effort] = body.effort

    reload_into(server, update_config(server, mutate), *role)
    return {"ok": True, **_view(server, role)}


@router.put("/settings/system-model")
def set_system_model(request: Request, body: RoleModelBody) -> dict:
    """The model behind the scheduler's own calls — authoring a routine, suggesting a workflow —
    and the fallback of the other roles. Setting it is what makes the instance `llm_ready`.
    """
    return _save(request, SYSTEM, body, clearable=False)


@router.put("/settings/tool-call-model")
def set_tool_call_model(request: Request, body: RoleModelBody) -> dict:
    """The fleet-wide default for the TOOL_CALL role, the cheap half of a routine's work. Unset,
    the role falls through to the system model; a routine's own `models.tool_call` always wins.
    """
    return _save(request, TOOL_CALL, body)


@router.put("/settings/compaction-model")
def set_compaction_model(request: Request, body: RoleModelBody) -> dict:
    """The model that archives a long run's context. Unset, archival uses the tool-call role's
    own model and effort.
    """
    return _save(request, COMPACTION, body)


@router.put("/settings/uncensored-model")
def set_uncensored_model(request: Request, body: RoleModelBody) -> dict:
    """The fleet-wide default for the UNCENSORED role, where a classifier refusal is referred.
    Unset, a routine naming none of its own refers nothing; its own model (or `off`) wins.
    """
    return _save(request, UNCENSORED, body)
