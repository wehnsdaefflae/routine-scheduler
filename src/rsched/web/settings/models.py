"""The model catalog's routes: named models bound to an endpoint, each with its own attributes.

PUT replaces a whole row and is the operator's; PATCH `…/row` changes named leaves of one
EXISTING row and is how a decision's `model_row` patch is applied. `model_views` is the row as
every model picker reads it: the raw config, what each attribute resolves to, and what looks
wrong about it.
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from rsched.config import (
    DEFAULT_MODEL_MAX_TOKENS,
    NATIVE_MM_KINDS,
    EndpointConfig,
    ModelConfig,
    ServerConfig,
)
from rsched.config.store import rewrite_block
from rsched.endpoints.catalog import limits
from rsched.endpoints.window import discovered, effective_window_pair, fit_fields

from .checks import found, require_loadable
from .role_models import COMPACTION, TOOL_CALL, UNCENSORED, role_models_view

router = APIRouter()

#: Below this, an output cap likely truncates a reasoning model's think-and-answer turn.
MIN_PLAUSIBLE_MAX_TOKENS = 4096
#: The modality opt-ins that inherit nothing: an off one is dropped from the row, because a
#: stored `false` would only say what its absence says. (`multimodal: false` overrides a kind
#: default, so it is kept.)
OPT_INS = ("audio", "video")
#: The roles a model must be cleared from before it can be deleted, as the refusal names them.
#: The system model is apart: it can only be reassigned.
_CLEARABLE = {COMPACTION.model: "compaction model", TOOL_CALL.model: "fleet tool-call model",
              UNCENSORED.model: "fleet uncensored model"}


# ---- the row as the console reads it ------------------------------------------------------

def _max_tokens_warning(mc: ModelConfig, ep: EndpointConfig | None, limits_row: dict,
                        served: bool | None) -> str | None:
    """What is wrong with a model's output cap, or None. Unset is the normal state — the
    provider's figure applies — so only a model on the FLOOR, an implausible hand value and one
    that contradicts the window are flagged.

    `served` (`limits.serves`) tells the floor's causes apart: an id the catalog lacks is a
    typo, one it lists without figures needs a hand value, and None means the provider
    publishes no catalog to say which.
    """
    configured = mc.max_tokens or (ep.max_tokens if ep else None)
    if not configured and not limits_row.get("max_output_tokens"):
        floor = f"the floor ({DEFAULT_MODEL_MAX_TOKENS:,}) applies"
        if served is False:
            return (f"this provider does not list a model id {mc.model!r} — {floor}. Fix the "
                    "id to one the endpoint serves (its catalog is what was checked)")
        if served:
            return (f"the provider serves this id but publishes no output limit for it — "
                    f"{floor}. Set the real limit here; discovery cannot fill it in")
        return (f"no provider limit found for this model id — {floor}. Check the id is one "
                "this provider actually serves, or set the real limit here")
    if not configured:
        return None
    if configured < MIN_PLAUSIBLE_MAX_TOKENS:
        return (f"max_tokens {configured:,} is implausibly low "
                f"(< {MIN_PLAUSIBLE_MAX_TOKENS:,}) — reasoning models need room to think "
                "AND answer")
    ctx, _ = effective_window_pair(mc, ep, limits_row)
    if configured > ctx:
        return (f"max_tokens {configured:,} tokens exceeds the "
                f"model's context window ({ctx:,} tokens)")
    return None


def _window_warning(mc: ModelConfig, limits_row: dict) -> str | None:
    """A hand-set context window that disagrees with the provider's own figure. Sizing down is a
    legitimate budget the engine honours, but the value is usually a stale guess, and nothing
    else would ever surface it.
    """
    provider = limits_row.get("context_tokens")
    if not mc.context_tokens or not provider:
        return None
    mine = mc.context_tokens
    if mine < provider * 0.9:
        return (f"this model is capped at ~{mine:,} tokens by hand; its provider reports "
                f"{provider:,}. Clear the field to use the full window.")
    if mine > provider * 1.1:
        return (f"this model claims ~{mine:,} tokens by hand; its provider reports only "
                f"{provider:,}. Clear the field unless you know better than the provider.")
    return None


def _model_view(server: ServerConfig, mc: ModelConfig) -> dict:
    """One row: its config, the effective value of what it may leave unset, the warnings, and
    the window sizing the pickers label it with (`window.fit`).
    """
    ep = server.endpoints.get(mc.endpoint)
    limits_row = discovered(server, mc)
    served = limits.serves(server.routines_home, mc.endpoint, mc.model)
    window = fit_fields(mc, ep, limits_row)
    return {"name": mc.name, "endpoint": mc.endpoint, "model": mc.model,
            "multimodal": mc.multimodal, "temperature": mc.temperature,
            "audio": mc.audio, "video": mc.video,
            "context_tokens": mc.context_tokens,
            "max_tokens": mc.max_tokens, "fallbacks": list(mc.fallbacks),
            "note": mc.note,
            "multimodal_effective": mc.multimodal if mc.multimodal is not None
            else (ep is not None and ep.kind in NATIVE_MM_KINDS),
            # 0 when nothing states a window, where `window` falls to the engine's floor
            "context_effective": (mc.context_tokens or limits.window_tokens(limits_row)
                                  or (ep.context_tokens if ep else 0)),
            "max_tokens_effective": window["max_output_tokens"],
            "served": served,
            "max_tokens_warning": _max_tokens_warning(mc, ep, limits_row, served),
            "window_warning": _window_warning(mc, limits_row),
            "window": window}


def model_views(server: ServerConfig) -> list[dict]:
    """Every catalog model's row."""
    return [_model_view(server, mc) for mc in server.models.values()]


@router.get("/settings/models")
def list_models(request: Request) -> dict:
    """The model catalog and the role models — what the model pickers read."""
    server = request.app.state.server
    return {"models": model_views(server), **role_models_view(server)}


# ---- saving a row -------------------------------------------------------------------------

def _rewrite(request: Request, mutate: Callable[[dict], None]) -> dict:
    """One save of the `models` block, answered with the loader's problems."""
    return {"ok": True, "problems": rewrite_block(
        request.app.state.server, "models", mutate, "models")}


class ModelBody(BaseModel):
    """A whole row. None on an attribute inherits the endpoint's default."""

    name: str
    endpoint: str
    model: str
    multimodal: bool | None = None
    audio: bool = False
    video: bool = False
    context_tokens: int | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    fallbacks: list[str] = []         # ordered failover chain (catalog model names)
    note: str = ""                    # when to use this model: advice to a run choosing one


@router.post("/settings/models")
@router.put("/settings/models/{name}")
def upsert_model(request: Request, body: ModelBody, name: str | None = None) -> dict:
    """Create or replace one row. An unset attribute is left out of it, so it inherits."""
    server = request.app.state.server
    if body.endpoint not in server.endpoints:
        raise HTTPException(400, f"unknown endpoint {body.endpoint!r} — add it first")
    key = name or body.name
    for fb in body.fallbacks:
        if fb == key:
            raise HTTPException(400, "a model cannot name itself as a fallback")
        if fb not in server.models:
            raise HTTPException(400, f"fallback {fb!r} is not a catalog model — add it first")

    def mutate(models: dict) -> None:
        models[key] = {k: v for k, v in body.model_dump(exclude={"name"}).items()
                       if v not in ("", None, []) and not (k in OPT_INS and v is False)}

    return _rewrite(request, mutate)


@router.delete("/settings/models/{name}")
def delete_model(request: Request, name: str) -> dict:
    """Remove a row nothing points at: no role model, no other row's failover chain."""
    server = request.app.state.server
    found(server.models, name, "model")
    if server.system_model == name:
        raise HTTPException(400, f"{name!r} is the system model — reassign the system model first")
    for field, what in _CLEARABLE.items():
        if getattr(server, field) == name:
            raise HTTPException(400, f"{name!r} is the {what} — reassign or clear it first")
    users = [m.name for m in server.models.values() if name in m.fallbacks]
    if users:
        raise HTTPException(400, f"{name!r} is a fallback of {users} — remove it there first")
    return _rewrite(request, lambda models: models.pop(name, None))


class ModelRowPatch(BaseModel):
    """The row PATCH body, one optional field per proposable leaf.

    This model IS the allow-list: a field outside it is a 422 naming it. `name` and `model`
    identify the row and `fallbacks` is a routing chain — changing one replaces the model
    rather than adjusting it. `tests/engine/loop/test_configflow.py` pins the fields to
    `configflow.MODEL_ROW_PATCH_FIELDS`, the vocabulary a patch is judged against when filed.
    """

    model_config = ConfigDict(extra="forbid")

    endpoint: str | None = None
    context_tokens: int | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    multimodal: bool | None = None
    audio: bool | None = None
    video: bool | None = None


@router.patch("/settings/models/{name}/row")
def patch_model_row(request: Request, name: str, body: ModelRowPatch) -> dict:
    """Apply the named fields to one existing row, all or none: a half-applied change would
    settle the decision that proposed it as handled. An unknown row is a 404, never created.
    """
    server = request.app.state.server
    if name not in server.models:
        raise HTTPException(404, f"no model {name!r} — this route changes an existing catalog "
                                 f"row and never creates one")
    updates = body.model_dump(exclude_none=True)
    if not updates:
        return {"ok": True, "updated": [], "problems": []}
    if (ep := updates.get("endpoint")) and ep not in server.endpoints:
        raise HTTPException(400, f"unknown endpoint {ep!r} — add it first")
    require_loadable(ModelConfig, {**server.models[name].model_dump(), **updates})

    def mutate(models: dict) -> None:
        row = models.get(name) or {}
        for field, value in updates.items():
            if field in OPT_INS and value is False:
                row.pop(field, None)
            else:
                row[field] = value
        models[name] = row

    return {**_rewrite(request, mutate), "updated": sorted(updates)}
