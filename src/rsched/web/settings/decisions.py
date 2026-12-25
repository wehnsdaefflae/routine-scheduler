"""The decision catalog's routes: CRUD over config.yaml's `decision_endpoints` and
`decision_models`, the two defaults, and a live yes/no probe (docs/decision-models.md).

Its own catalog beside the chat one, because a decision model returns probabilities, never
text, so no chat role may resolve into one. The routes mirror the chat ones in shape, so the
console renders both the same way.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from rsched.config import ServerConfig
from rsched.config.decisions import (
    DECISION_MEDIA_DEFAULT,
    DECISION_PROTOCOLS,
    DEFAULT_DECISION_TIMEOUT_S,
    DecisionEndpointConfig,
    DecisionModelConfig,
    multimodal_effective,
)
from rsched.config.store import reload_into, rewrite_block, update_config
from rsched.endpoints.base import EndpointError
from rsched.endpoints.credentials import api_key_source, resolve_inline_key
from rsched.endpoints.decisions import (
    DEFAULT_BASE_URLS,
    DecisionQuestion,
    decide,
    resolve_decision,
)

from .checks import found

router = APIRouter()

#: The live fields every decision save mirrors.
MIRROR = ("decision_endpoints", "decision_models", "decision_model", "decision_media_model")
#: The probe: a question with one obvious answer, so a working model shows P(yes) near 1.
PROBE_EVIDENCE = "Water at sea level boils at 100 degrees Celsius."
PROBE = DecisionQuestion("probe", "yes_no",
                         "Does water at sea level boil at 100 degrees Celsius?")


def _endpoint_view(name: str, ep: DecisionEndpointConfig) -> dict:
    src = api_key_source(api_key=ep.api_key, key_var=ep.key_var, key_env_file=ep.key_env_file)
    return {"name": name, "protocol": ep.protocol, "base_url": ep.base_url,
            "default_base_url": DEFAULT_BASE_URLS[ep.protocol], "key_var": ep.key_var,
            "key_env_file": ep.key_env_file, "timeout_s": ep.timeout_s,
            "images_default": DECISION_MEDIA_DEFAULT[ep.protocol],
            "has_inline_key": bool(ep.api_key), "key_source": src}


def takes_images(server: ServerConfig, mc: DecisionModelConfig) -> bool:
    """Whether a catalog decision model is sent the images a call carries."""
    return multimodal_effective(mc, server.decision_endpoints.get(mc.endpoint))


def _model_view(server: ServerConfig, mc: DecisionModelConfig) -> dict:
    ep = server.decision_endpoints.get(mc.endpoint)
    return {"name": mc.name, "endpoint": mc.endpoint, "model": mc.model,
            "multimodal": mc.multimodal, "images": takes_images(server, mc),
            "protocol": ep.protocol if ep else None}


@router.get("/settings/decisions")
def list_decisions(request: Request) -> dict:
    """The whole decision catalog: endpoints, models, and the two defaults."""
    server = request.app.state.server
    return {"protocols": list(DECISION_PROTOCOLS),
            "endpoints": [_endpoint_view(n, e) for n, e in server.decision_endpoints.items()],
            "models": [_model_view(server, m) for m in server.decision_models.values()],
            "decision_model": server.decision_model or None,
            "decision_media_model": server.decision_media_model or None}


def _rewrite(request: Request, key: str, mutate: Callable[[dict], None]) -> dict:
    """One save of the `key` block, answered with the loader's problems."""
    return {"ok": True,
            "problems": rewrite_block(request.app.state.server, key, mutate, *MIRROR)}


class DecisionEndpointBody(BaseModel):
    """A decision endpoint as the console saves it."""

    name: str = Field(min_length=1)
    protocol: str
    base_url: str = ""
    api_key: str = ""
    key_env_file: str = ""
    key_var: str = ""
    timeout_s: int = Field(DEFAULT_DECISION_TIMEOUT_S, ge=5, le=3600)


@router.post("/settings/decision-endpoints")
@router.put("/settings/decision-endpoints/{name}")
def upsert_decision_endpoint(request: Request, body: DecisionEndpointBody,
                             name: str | None = None) -> dict:
    """Create or replace one decision endpoint. A blank `api_key` or `key_env_file` keeps the
    saved one; any other blank field is cleared.
    """
    if body.protocol not in DECISION_PROTOCOLS:
        raise HTTPException(400, f"protocol must be one of {list(DECISION_PROTOCOLS)}")
    key = name or body.name.strip()

    def mutate(block: dict) -> None:
        prev = block.get(key, {})
        spec = {k: v for k, v in body.model_dump(exclude={"name"}).items() if v != ""}
        resolve_inline_key(spec, prev, submitted=body.model_fields_set, api_key=body.api_key)
        if "key_env_file" not in spec and prev.get("key_env_file"):
            spec["key_env_file"] = prev["key_env_file"]
        block[key] = spec

    return _rewrite(request, "decision_endpoints", mutate)


@router.delete("/settings/decision-endpoints/{name}")
def delete_decision_endpoint(request: Request, name: str) -> dict:
    """Remove a decision endpoint no decision model uses."""
    server = request.app.state.server
    found(server.decision_endpoints, name, "decision endpoint")
    used = [m.name for m in server.decision_models.values() if m.endpoint == name]
    if used:
        raise HTTPException(400, f"{name!r} still serves decision model(s) {used} — reassign "
                                 "or delete them first")
    return _rewrite(request, "decision_endpoints", lambda block: block.pop(name, None))


class DecisionModelBody(BaseModel):
    """A decision model as the console saves it."""

    name: str = Field(min_length=1)
    endpoint: str
    model: str = Field(min_length=1)
    multimodal: bool | None = None   # None = the protocol's default


@router.post("/settings/decision-models")
@router.put("/settings/decision-models/{name}")
def upsert_decision_model(request: Request, body: DecisionModelBody,
                          name: str | None = None) -> dict:
    """Create or replace one decision model, bound to a configured decision endpoint."""
    if body.endpoint not in request.app.state.server.decision_endpoints:
        raise HTTPException(400, f"unknown decision endpoint {body.endpoint!r} — add it first")
    key = name or body.name.strip()

    def mutate(block: dict) -> None:
        block[key] = body.model_dump(exclude={"name"}, exclude_none=True)

    return _rewrite(request, "decision_models", mutate)


@router.delete("/settings/decision-models/{name}")
def delete_decision_model(request: Request, name: str) -> dict:
    """Remove a decision model that is neither default."""
    server = request.app.state.server
    found(server.decision_models, name, "decision model")
    if name in (server.decision_model, server.decision_media_model):
        raise HTTPException(400, f"{name!r} is a default decision model — choose another "
                                 "default first")
    return _rewrite(request, "decision_models", lambda block: block.pop(name, None))


class DefaultsBody(BaseModel):
    """The two defaults; a blank one clears it."""

    decision_model: str = ""
    decision_media_model: str = ""


@router.put("/settings/decision-defaults")
def set_decision_defaults(request: Request, body: DefaultsBody) -> dict:
    """Set the default decision model and the default for a call that carries images."""
    server = request.app.state.server
    for value in (body.decision_model, body.decision_media_model):
        if value and value not in server.decision_models:
            raise HTTPException(400, f"unknown decision model {value!r}")
    media = server.decision_models.get(body.decision_media_model)
    if media is not None and not takes_images(server, media):
        raise HTTPException(400, f"{body.decision_media_model!r} does not take images")

    def apply(raw: dict) -> None:
        raw["decision_model"] = body.decision_model
        raw["decision_media_model"] = body.decision_media_model

    path = update_config(server, apply)
    return {"ok": True, "problems": reload_into(server, path, *MIRROR)}


@router.post("/settings/decision-models/{name}/test")
async def test_decision_model(request: Request, name: str) -> dict:
    """One live yes/no question with an obvious answer: latency, P(yes) and usage back."""
    server = request.app.state.server
    found(server.decision_models, name, "decision model")

    def call() -> dict:
        endpoint, ref = resolve_decision(server, name)
        start = time.monotonic()
        result = decide(endpoint, ref, PROBE_EVIDENCE, [], [PROBE], timeout=90,
                        purpose=f"Test decision model {name}")
        answer = result.answers[0]
        return {"ok": True, "latency_ms": round((time.monotonic() - start) * 1000),
                "probability": answer.probability, "refused": answer.refused,
                "served_by": result.model or ref.model, "usage": result.usage}

    try:
        return await asyncio.to_thread(call)
    except EndpointError as exc:
        return {"ok": False, "error": str(exc), "auth": exc.auth}
