"""The endpoint registry: a configured endpoint's adapter, and a catalog model NAME or a
routine ROLE resolved to the endpoint and `ModelRef` that serve it.

Every adapter leaves here wrapped (`InstrumentedEndpoint`), so no call reaches a transport
unobserved. Resolution reads config and the discovered-limits cache and never fetches: it is on
the per-turn path. The `for_*` resolvers are cooldown-aware — they answer the chain member
`failover.pick` says is serving.
"""

from __future__ import annotations

from collections.abc import Callable

from rsched.config import (
    NATIVE_MM_KINDS,
    EndpointConfig,
    ModelRef,
    ServerConfig,
    chain_names,
    role_default_model,
    uncensored_model,
)

from . import failover, window
from .base import ChatEndpoint, EndpointError
from .catalog import limits
from .instrument import InstrumentedEndpoint
from .wire.anthropic_api import AnthropicEndpoint
from .wire.openai_compat import OpenAICompatEndpoint

#: One resolved model: the endpoint that serves it and how to call it there.
Resolved = tuple[InstrumentedEndpoint, ModelRef]

_KINDS: dict[str, Callable[[EndpointConfig], ChatEndpoint]] = {
    "openai": OpenAICompatEndpoint,
    "anthropic": AnthropicEndpoint,
}


def make_endpoint(cfg: EndpointConfig) -> ChatEndpoint:
    """The bare adapter for one configured endpoint, by its wire `kind`."""
    try:
        return _KINDS[cfg.kind](cfg)
    except KeyError:
        raise EndpointError(f"unknown endpoint kind {cfg.kind!r} for {cfg.name!r}") from None


class EndpointRegistry:
    """Builds each adapter once, by config name, and resolves models against one server
    config.
    """

    def __init__(self, server: ServerConfig):
        self.server = server
        self._cache: dict[str, ChatEndpoint] = {}

    def get(self, name: str) -> InstrumentedEndpoint:
        """The configured endpoint `name`: its cached adapter in a fresh observing wrapper."""
        if name not in self._cache:
            cfg = self.server.endpoints.get(name)
            if cfg is None:
                raise EndpointError(f"endpoint {name!r} is not configured")
            self._cache[name] = make_endpoint(cfg)
        return InstrumentedEndpoint(self._cache[name], self.server.routines_home)

    def resolve(self, name: str, effort: str | None = None) -> Resolved:
        """A catalog model NAME as its serving endpoint and a fully resolved `ModelRef`.

        `effort` is the CALLER's — a role's setting; the catalog entry carries none. Window and
        output cap follow `window.effective_window_pair`; `multimodal` and `temperature` fall
        back to the endpoint's; `audio` and `video` inherit nothing.
        """
        mc = self.server.models.get(name)
        if mc is None:
            raise EndpointError(f"model {name!r} is not in the catalog")
        ep_cfg = self.server.endpoints.get(mc.endpoint)
        if ep_cfg is None:
            raise EndpointError(
                f"model {name!r} names endpoint {mc.endpoint!r}, which is not configured")
        found = limits.lookup(self.server.routines_home, mc.endpoint, mc.model)
        context_tokens, max_tokens = window.effective_window_pair(mc, ep_cfg, found)
        ref = ModelRef(
            endpoint=mc.endpoint, model=mc.model, effort=effort or None,
            multimodal=(mc.multimodal if mc.multimodal is not None
                        else ep_cfg.kind in NATIVE_MM_KINDS),
            audio=mc.audio, video=mc.video,
            context_tokens=context_tokens,
            temperature=mc.temperature if mc.temperature is not None else ep_cfg.temperature,
            max_tokens=max_tokens, name=name)
        return self.get(mc.endpoint), ref

    def resolve_chain(self, name: str, effort: str | None = None) -> list[Resolved]:
        """The model and its fallbacks, transitively and breadth-first (`config.chain_names`),
        every member at the ONE `effort` the caller chose: a failover never changes how hard
        the work is thought about.

        A fallback the registry cannot resolve is dropped from the ladder and never fatal — the
        config loader reports it, and the primary's resolution must survive it.
        """
        chain = [self.resolve(name, effort)]
        for fallback in chain_names(self.server, name)[1:]:
            try:
                chain.append(self.resolve(fallback, effort))
            except EndpointError:
                pass
        return chain

    def for_model_chain(self, role: str, models: dict[str, str],
                        efforts: dict[str, str]) -> list[Resolved]:
        """A routine role's whole failover chain, primary first, at the role's effort.

        A role the routine left unset runs the instance default for it
        (`config.role_default_model`), at the role's own effort when the routine names one,
        else at the effort belonging to the default that answered.
        """
        if name := models.get(role):
            return self.resolve_chain(name, efforts.get(role))
        name, effort = role_default_model(self.server, role)
        if not name:
            raise EndpointError(f"no model configured for {role!r} (and no system_model fallback)")
        return self.resolve_chain(name, efforts.get(role) or effort)

    def for_model(self, role: str, models: dict[str, str],
                  efforts: dict[str, str]) -> Resolved:
        """The member serving one of a routine's model roles."""
        return failover.pick(self.for_model_chain(role, models, efforts))

    def for_name(self, name: str, effort: str | None = None) -> Resolved:
        """The member serving a catalog model named outright — a per-call `model` override.
        Raises `EndpointError` for a name the catalog does not carry.
        """
        return failover.pick(self.resolve_chain(name, effort))

    def for_uncensored(self, models: dict[str, str],
                       efforts: dict[str, str]) -> Resolved | None:
        """The routine's uncensored model, the target a refused call is re-referred to: its own
        `models.uncensored`, else the instance's (`config.uncensored_model`). None means
        referral is off. Never the system model — referring a refusal to the censored default
        would be pointless.
        """
        name = uncensored_model(self.server, models)
        if not name:
            return None
        effort = efforts.get("uncensored") or (
            "" if models.get("uncensored") else role_default_model(self.server, "uncensored")[1])
        return failover.pick(self.resolve_chain(name, effort or None))

    def for_system(self) -> Resolved:
        """The member serving the instance's `system_model` — the one model for machine work
        that belongs to no routine.
        """
        if not self.server.system_model:
            raise EndpointError("no system_model configured")
        return failover.pick(self.resolve_chain(self.server.system_model,
                                                self.server.system_effort))
