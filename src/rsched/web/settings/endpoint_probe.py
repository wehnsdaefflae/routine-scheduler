"""Asking an endpoint about itself: the model ids it serves, and one live test call.

Apart from `endpoints`, which only stores the config: these go out to the network, so they can
be slow, fail or cost money, and a settings save is never held up by a provider that is down.
Failure is an answer here — the page shows it, with what a known proxy error means in words.
"""

from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, Request
from pydantic import BaseModel

from rsched.core.schema_guard import SchemaViolation, parse_reply
from rsched.endpoints import EndpointRegistry
from rsched.endpoints.base import EndpointError
from rsched.endpoints.catalog import providers

from .checks import found

router = APIRouter()

TEST_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["answer"],
               "properties": {"answer": {"type": "integer"}}}

#: (substring of the error text, what it means and what to do) — first match wins. A
#: subscription proxy relays upstream errors that read like a scheduler defect when they are not.
FAILURE_MEANINGS: tuple[tuple[str, str], ...] = (
    ("Requested entity was not found", (
        "The proxy lists this model, but its upstream provider answered NOT FOUND: the model is "
        "not enabled for this account (yet). Providers publish a model before they switch it "
        "on, and a proxy's own list can run ahead of that. Nothing here is misconfigured — try "
        "again later, or pick a model the provider does serve.")),
    ("unknown provider for model", (
        "No signed-in account on the proxy serves this model id. Sign in (or re-authenticate) "
        "the provider that serves it from this card, or choose an id from the list.")),
    ("auth_unavailable", (
        "Every account that could serve this model is unavailable right now — cooling down "
        "after an error or out of quota. The accounts listed on this card say which, and when "
        "it retries.")),
)


def explain_failure(error: str) -> str:
    """The plain-words meaning of a failed call's error text, or "" when none is known."""
    return next((meaning for needle, meaning in FAILURE_MEANINGS if needle in error), "")


@router.get("/settings/endpoints/{name}/model-ids")
async def endpoint_model_ids(request: Request, name: str) -> dict:
    """The model ids this endpoint itself says it serves, for the model-id pickers. An
    unanswered listing is `{"ok": false, "error": …}`, and the page falls back to a text box.
    """
    return await asyncio.to_thread(
        providers.list_ids, found(request.app.state.server.endpoints, name, "endpoint"))


class TestBody(BaseModel):
    model: str


@router.post("/settings/endpoints/{name}/test")
async def test_endpoint(request: Request, name: str, body: TestBody) -> dict:
    """One small schema-bound question to a raw provider model id: latency, usage, and whether
    the reply kept the schema.
    """
    server = request.app.state.server
    found(server.endpoints, name, "endpoint")
    ep = EndpointRegistry(server).get(name)

    def call() -> dict:
        start = time.monotonic()
        # Not through `endpoints/subcall`: that forwards a resolved model's token cap and
        # temperature, and this names a raw model id the test must send as it is.
        completion = ep.complete(
            [{"role": "user",
              "content": "What is 2+3? Reply as one JSON object matching the schema."}],
            model=body.model, schema=TEST_SCHEMA, timeout=90,
            purpose=f"Test endpoint {name}", kind="test")
        latency = round((time.monotonic() - start) * 1000)
        schema_ok, value = True, None
        try:
            obj = completion.parsed if completion.parsed is not None else parse_reply(
                completion.text, TEST_SCHEMA)
            value = obj.get("answer")
        except SchemaViolation:
            schema_ok = False
        return {"ok": True, "latency_ms": latency, "schema_ok": schema_ok,
                "answer": value, "usage": completion.usage}

    try:
        return await asyncio.to_thread(call)
    except EndpointError as exc:
        return {"ok": False, "error": str(exc), "auth": exc.auth,
                "hint": explain_failure(str(exc))}
