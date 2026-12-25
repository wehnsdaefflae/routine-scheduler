"""The `list_models` action: what a run's model roles resolve to, and every model it may name.

A run chooses a child's model, or one for a model-call util, from this real catalog rather than
from a remembered name. Read-only; nothing here buys inference.
"""

from __future__ import annotations

import json

from rsched.config import ModelRef
from rsched.config.base import supervisor_role
from rsched.endpoints.base import EndpointError
from rsched.endpoints.decisions import decision_catalog
from rsched.engine.loop.run_context import RunContext
from rsched.engine.observations.truncation import truncate


def _binding(ref: ModelRef) -> dict:
    return {"catalog": ref.name, "endpoint": ref.endpoint, "model": ref.model}


def _role(ctx: RunContext, role: str) -> dict:
    """What one role resolves to now, or the error that keeps it from resolving."""
    try:
        return _binding(ctx.registry.for_model(role, ctx.routine.models, ctx.routine.efforts)[1])
    except EndpointError as exc:
        return {"error": str(exc)}


def _uncensored(ctx: RunContext) -> dict | None:
    """The uncensored role, which alone may be unset: null then."""
    try:
        target = ctx.registry.for_uncensored(ctx.routine.models, ctx.routine.efforts)
    except EndpointError as exc:
        return {"error": str(exc)}
    return _binding(target[1]) if target else None


def _supervisor(ctx: RunContext) -> dict:
    """The supervisor role, and whether it is its own choice or follows `main`."""
    role = supervisor_role(ctx.routine.models)
    bound = _role(ctx, role)
    return bound if "error" in bound else {**bound, "configured": role == "supervisor"}


def _catalog_row(ctx: RunContext, name: str) -> dict:
    """One catalog model as a run may choose it, with the operator's "when to use" line."""
    try:
        _, ref = ctx.registry.resolve(name)
    except EndpointError as exc:
        return {"name": name, "error": str(exc)}
    entry = ctx.server.models[name]
    return {"name": name, "endpoint": ref.endpoint, "model": ref.model,
            "multimodal": ref.multimodal, "context_tokens": ref.context_tokens,
            "fallbacks": list(entry.fallbacks),
            **({"when_to_use": entry.note} if entry.note else {})}


def do_list_models(ctx: RunContext) -> dict:
    """The role bindings, the chat catalog, the configured endpoints and the decision catalog. A
    role or model that fails to resolve carries its own error instead of vanishing.
    """
    out: dict = {
        "kind": "list_models",
        "roles": {"main": _role(ctx, "main"), "tool_call": _role(ctx, "tool_call"),
                  "uncensored": _uncensored(ctx), "supervisor": _supervisor(ctx)},
        "models": [_catalog_row(ctx, name) for name in sorted(ctx.server.models)],
        # never a key: name, kind and address only
        "endpoints": [{"name": name, "kind": cfg.kind, "base_url": cfg.base_url}
                      for name, cfg in sorted((ctx.server.endpoints or {}).items())],
        "note": ("a child's `model` field takes one of these catalog names, or a role "
                 "(main/tool_call/uncensored/supervisor), and defaults to main; a "
                 "model-call util takes the same names and roles")}
    if ctx.server.decision_models:
        # Listed apart: a decision model answers a different contract, and a name from one
        # catalog must not be passed where the other is meant.
        out["decision_models"] = decision_catalog(ctx.server, ctx.routine.models)
        out["note"] += ("; a TYPED question takes a decision_models name instead (default: the "
                        "one marked default for its payload)")
    return out


def format_models(obs: dict, kind: str) -> str | None:
    """The list_models observation, whole: the generic renderer cuts too short for a catalog."""
    if kind != "list_models":
        return None
    body = {k: v for k, v in obs.items() if k != "kind"}
    text, _ = truncate(json.dumps(body, ensure_ascii=False, separators=(",", ":")))
    return f"OBSERVATION (list_models):\n{text}"
