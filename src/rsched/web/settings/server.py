"""The instance's own scalar config, saved two ways: PUT is the settings panel's save of the
runtime knobs, PATCH applies a decision's `config_patch` to the knobs and the catalog pointers.

Both judge every value before writing any, and mirror the save onto the live `ServerConfig`.
What neither accepts is the boundary: homes, bind address, port, tokens and source repo are
install-time, and the catalogs (which carry credentials) have CRUD routes of their own.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from rsched.config import EFFORT_LEVELS, ServerConfig
from rsched.config.store import reload_into, update_config

from .checks import require_loadable
from .decisions import takes_images
from .role_models import ROLE_MODELS

router = APIRouter()


class ServerBody(BaseModel):
    """The runtime knobs. The three addresses belong to the DEPLOYMENT: whether such a port is
    reachable depends on the host's networking, so nothing can derive them.
    """

    sandbox: str | None = None
    max_concurrent_runs: int | None = None
    registry_rescan_s: int | None = None
    github_client_id: str | None = None
    browser_view_url: str | None = None      # the noVNC page showing the shared browser
    desktop_broker_url: str | None = None    # the broker listing the agent desktops
    desktop_view_url: str | None = None      # the noVNC page showing every desktop's screen


class ServerPatch(ServerBody):
    """The instance PATCH body: the knobs plus the pointers into the catalogs.

    This model IS the allow-list. A field outside it is a 422 naming it, never silently
    dropped: the caller would be told a change was applied that was not.
    `tests/engine/loop/test_configflow.py` pins the fields to `configflow.SERVER_PATCH_FIELDS`, the
    vocabulary a patch is judged against when it is filed.
    """

    model_config = ConfigDict(extra="forbid")

    system_model: str | None = None
    system_effort: str | None = None
    system_tool_call_model: str | None = None
    system_tool_call_effort: str | None = None
    system_uncensored_model: str | None = None
    system_uncensored_effort: str | None = None
    compaction_model: str | None = None
    compaction_effort: str | None = None
    decision_model: str | None = None
    decision_media_model: str | None = None


#: The address fields, each with the example its refusal offers.
URL_FIELDS = {
    "browser_view_url": "http://host:6080/vnc.html",
    "desktop_broker_url": "http://172.30.7.20:8790",
    "desktop_view_url": "http://172.30.7.20:6080/vnc.html",
}


def _normalize_urls(updates: dict) -> None:
    """Strip each address of its trailing slash, in place. One that is not absolute is a 400: a
    server-side relay dials it, so a bare host would only fail when it is used.
    """
    for field, example in URL_FIELDS.items():
        if not updates.get(field):
            continue
        url = updates[field].strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            raise HTTPException(400, f"{field} must start with http:// or https:// — it is an "
                                     f"address this console dials, e.g. {example}")
        updates[field] = url


def _pointer_problem(server: ServerConfig, updates: dict) -> str:
    """Why a named pointer would not load, or "": the loader silently reverts one the catalog
    lacks, which would leave a decision recorded as applied and not in effect. A blank value
    clears the pointer and always passes.
    """
    for role in ROLE_MODELS:
        if (name := updates.get(role.model)) and name not in server.models:
            return f"{role.model}: {name!r} is not a catalog model — add it to the catalog first"
    for role in ROLE_MODELS:
        if (level := updates.get(role.effort)) and level not in EFFORT_LEVELS:
            return f"{role.effort}: must be one of {', '.join(EFFORT_LEVELS)} (or blank)"
    for field in ("decision_model", "decision_media_model"):
        if (name := updates.get(field)) and name not in server.decision_models:
            return (f"{field}: {name!r} is not a decision model — the decide catalog is its own "
                    f"(`decision_models`), separate from the chat catalog")
    media = updates.get("decision_media_model")
    if media and not takes_images(server, server.decision_models[media]):
        return (f"decision_media_model: {media!r} does not take images — it is the default for "
                f"a decide call that carries them")
    return ""


def _restart_for(updates: dict) -> list[str]:
    """The saved fields only a restart puts in effect: the run semaphore is sized at startup."""
    return [field for field in ("max_concurrent_runs",) if field in updates]


@router.get("/settings/server")
def get_server(request: Request) -> dict:
    server = request.app.state.server
    return {field: getattr(server, field) for field in ServerBody.model_fields}


@router.put("/settings/server")
def set_server(request: Request, body: ServerBody) -> dict:
    """Save the runtime knobs the panel sent."""
    updates = body.model_dump(exclude_none=True)
    if not updates:
        return {"ok": True, "updated": []}
    require_loadable(ServerConfig, updates)
    _normalize_urls(updates)
    server = request.app.state.server
    path = update_config(server, lambda raw: raw.update(updates))
    reload_into(server, path, *ServerBody.model_fields)
    return {"ok": True, "updated": list(updates), "restart_for": _restart_for(updates)}


@router.patch("/settings/server")
def patch_server(request: Request, body: ServerPatch) -> dict:
    """Apply the named instance fields, all or none: a half-applied change would settle the
    decision that proposed it as handled. `updated` names every applied field, because the
    Decisions page compares it with what it sent.
    """
    updates = body.model_dump(exclude_none=True)
    if not updates:
        return {"ok": True, "updated": [], "problems": []}
    require_loadable(ServerConfig, updates)
    _normalize_urls(updates)
    server = request.app.state.server
    if problem := _pointer_problem(server, updates):
        raise HTTPException(400, problem)
    path = update_config(server, lambda raw: raw.update(updates))
    return {"ok": True, "updated": sorted(updates),
            "problems": reload_into(server, path, *ServerPatch.model_fields),
            "restart_for": _restart_for(updates)}
