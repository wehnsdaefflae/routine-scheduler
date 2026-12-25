"""The chat endpoints' routes: CRUD over config.yaml's `endpoints` block.

An endpoint is a TRANSPORT: where completions go and how they authenticate. A key is never
returned, only where the live one comes from; and no save may leave an endpoint that had a
credential without one (`endpoints/credentials.py`).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.config import DEFAULT_CONTEXT_TOKENS, ENDPOINT_KINDS, EndpointConfig, SchemaMode
from rsched.config.store import rewrite_block
from rsched.endpoints.credentials import credential_problem, key_source, resolve_inline_key

from .checks import found
from .models import model_views
from .role_models import role_models_view

router = APIRouter()

#: Fields a save that leaves them unset keeps: the console's forms have no control for some, and
#: send others only when they are filled in.
KEPT_WHEN_UNSET = ("temperature", "extra_body", "max_tokens", "key_env_file", "tool_choice",
                   "gateway")
#: Fields a save keeps only when it does not send them: sent blank, they are cleared.
KEPT_WHEN_ABSENT = ("base_url", "key_var")


def _endpoint_view(name: str, ep: EndpointConfig) -> dict:
    return {"name": name, "kind": ep.kind, "base_url": ep.base_url,
            "key_env_file": ep.key_env_file, "key_var": ep.key_var,
            "schema_mode": ep.schema_mode, "tool_choice": ep.tool_choice,
            "context_tokens": ep.context_tokens,
            "temperature": ep.temperature, "max_tokens": ep.max_tokens,
            "extra_body": ep.extra_body, "gateway": ep.gateway,
            "has_inline_key": bool(ep.api_key), "key_source": key_source(ep)}


@router.get("/settings/endpoints")
def list_endpoints(request: Request) -> dict:
    """The endpoints with the model catalog and the role models: the Settings page in one read."""
    server = request.app.state.server
    return {"endpoints": [_endpoint_view(n, e) for n, e in server.endpoints.items()],
            "models": model_views(server), **role_models_view(server)}


def _rewrite(request: Request, mutate: Callable[[dict], None]) -> dict:
    """One save of the `endpoints` block, answered with the loader's problems."""
    return {"ok": True, "problems": rewrite_block(
        request.app.state.server, "endpoints", mutate, "endpoints", "system_model")}


class EndpointBody(BaseModel):
    """An endpoint as the console saves it."""

    name: str
    kind: str
    base_url: str = ""
    # Three states: absent or "" keeps a stored inline key, because the editor submits the
    # field blank on every unrelated edit; an explicit null clears it.
    api_key: str | None = ""
    key_env_file: str = ""
    key_var: str = ""
    # the loader's own vocabulary, so a mode it cannot load is refused rather than reverted
    schema_mode: SchemaMode = "json_schema"
    tool_choice: Literal["auto", "forced"] | None = None   # anthropic only
    # defaults the endpoint's catalog models inherit
    context_tokens: int = DEFAULT_CONTEXT_TOKENS
    temperature: float | None = None
    max_tokens: int | None = None
    extra_body: dict | None = None   # openai only: merged verbatim into every request body


@router.post("/settings/endpoints")
@router.put("/settings/endpoints/{name}")
def upsert_endpoint(request: Request, body: EndpointBody, name: str | None = None) -> dict:
    """Create or replace one endpoint. What a save may omit without losing it is
    `KEPT_WHEN_UNSET` and `KEPT_WHEN_ABSENT`; any other omitted field takes its default.
    """
    if body.kind not in ENDPOINT_KINDS:
        raise HTTPException(400, f"kind must be one of {ENDPOINT_KINDS} — direct model APIs only")
    key = name or body.name

    def mutate(endpoints: dict) -> None:
        spec = {k: v for k, v in body.model_dump(exclude={"name"}).items()
                if v not in ("", None)}
        prev = endpoints.get(key, {})
        resolve_inline_key(spec, prev, submitted=body.model_fields_set, api_key=body.api_key)
        for field in KEPT_WHEN_UNSET:
            if field not in spec and field in prev:
                spec[field] = prev[field]
        for field in KEPT_WHEN_ABSENT:
            if field not in body.model_fields_set and field in prev:
                spec[field] = prev[field]
        # Last, on the assembled spec, so it judges the endpoint as it would be loaded. Raising
        # here aborts the read-modify-write: nothing is written on a refusal.
        if problem := credential_problem(key, spec, prev):
            raise HTTPException(400, problem)
        endpoints[key] = spec

    return _rewrite(request, mutate)


@router.delete("/settings/endpoints/{name}")
def delete_endpoint(request: Request, name: str) -> dict:
    """Remove an endpoint no catalog model is bound to."""
    server = request.app.state.server
    found(server.endpoints, name, "endpoint")
    used = [m.name for m in server.models.values() if m.endpoint == name]
    if used:
        raise HTTPException(400, f"{name!r} still serves catalog model(s) {used} — reassign or "
                                 "delete them first")
    return _rewrite(request, lambda endpoints: endpoints.pop(name, None))
