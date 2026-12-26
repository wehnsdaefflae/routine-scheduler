"""A catalog model NAME, or a routine ROLE, resolved to the `ModelRef`s that would serve it.

Config and the discovered-limits cache, read and never fetched: no adapter is built and no
credential touched, so whoever may read the config may ask. The registry pairs each answer with
its endpoint, and picks by cooldown among them.
"""

from __future__ import annotations

from rsched.config import (
    NATIVE_MM_KINDS,
    ModelRef,
    ServerConfig,
    chain_names,
    role_default_model,
    uncensored_model,
)

from . import window
from .base import EndpointError
from .catalog import limits


def resolve_ref(server: ServerConfig, name: str, effort: str | None = None) -> ModelRef:
    """A catalog model NAME as a fully resolved `ModelRef`: config and the discovered-limits
    cache, no adapter and no credential.

    `effort` is the CALLER's — a role's setting; the catalog entry carries none. Window and
    output cap follow `window.effective_window_pair`; `multimodal` and `temperature` fall back to
    the endpoint's; `audio` and `video` inherit nothing.
    """
    mc = server.models.get(name)
    if mc is None:
        raise EndpointError(f"model {name!r} is not in the catalog")
    ep_cfg = server.endpoints.get(mc.endpoint)
    if ep_cfg is None:
        raise EndpointError(
            f"model {name!r} names endpoint {mc.endpoint!r}, which is not configured")
    found = limits.lookup(server.routines_home, mc.endpoint, mc.model)
    context_tokens, max_tokens = window.effective_window_pair(mc, ep_cfg, found)
    return ModelRef(
        endpoint=mc.endpoint, model=mc.model, effort=effort or None,
        multimodal=(mc.multimodal if mc.multimodal is not None
                    else ep_cfg.kind in NATIVE_MM_KINDS),
        audio=mc.audio, video=mc.video,
        context_tokens=context_tokens,
        temperature=mc.temperature if mc.temperature is not None else ep_cfg.temperature,
        max_tokens=max_tokens, name=name)


def ref_chain(server: ServerConfig, name: str, effort: str | None = None) -> list[ModelRef]:
    """The model and its fallbacks, transitively and breadth-first (`config.chain_names`), every
    member at the ONE `effort` the caller chose: a failover never changes how hard the work is
    thought about.

    A fallback that does not resolve is dropped from the ladder and never fatal — the config
    loader reports it, and the primary's resolution must survive it.
    """
    chain = [resolve_ref(server, name, effort)]
    for fallback in chain_names(server, name)[1:]:
        try:
            chain.append(resolve_ref(server, fallback, effort))
        except EndpointError:
            pass
    return chain


def role_ref_chain(server: ServerConfig, role: str, models: dict[str, str],
                   efforts: dict[str, str]) -> list[ModelRef]:
    """A routine role's whole failover chain, primary first, at the role's effort.

    A role the routine left unset runs the instance default for it (`config.role_default_model`),
    at the role's own effort when the routine names one, else at the effort belonging to the
    default that answered.
    """
    if name := models.get(role):
        return ref_chain(server, name, efforts.get(role))
    name, effort = role_default_model(server, role)
    if not name:
        raise EndpointError(f"no model configured for {role!r} (and no system_model fallback)")
    return ref_chain(server, name, efforts.get(role) or effort)


def uncensored_ref_chain(server: ServerConfig, models: dict[str, str],
                         efforts: dict[str, str]) -> list[ModelRef]:
    """The chain a refused call is re-referred to: the routine's own `models.uncensored`, else the
    instance's (`config.uncensored_model`); [] when referral is off. Never the system model —
    referring a refusal to the censored default would be pointless.
    """
    name = uncensored_model(server, models)
    if not name:
        return []
    effort = efforts.get("uncensored") or (
        "" if models.get("uncensored") else role_default_model(server, "uncensored")[1])
    return ref_chain(server, name, effort or None)
