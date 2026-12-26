"""The endpoint registry: a configured endpoint's adapter, and a catalog model NAME or a
routine ROLE resolved to the endpoint and `ModelRef` that serve it.

Every adapter leaves here wrapped (`InstrumentedEndpoint`), so no call reaches a transport
unobserved. What a name or a role resolves to is `resolve`'s; this pairs it with its endpoint. The
`for_*` resolvers are cooldown-aware — they answer the chain member `failover.pick` says is serving.
"""

from __future__ import annotations

from collections.abc import Callable

from rsched.config import EndpointConfig, ModelRef, ServerConfig

from . import failover
from .base import ChatEndpoint, EndpointError
from .instrument import InstrumentedEndpoint
from .resolve import ref_chain, resolve_ref, role_ref_chain, uncensored_ref_chain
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

    def _served(self, refs: list[ModelRef]) -> list[Resolved]:
        return [(self.get(ref.endpoint), ref) for ref in refs]

    def resolve(self, name: str, effort: str | None = None) -> Resolved:
        """`resolve_ref` with the endpoint that serves it."""
        ref = resolve_ref(self.server, name, effort)
        return self.get(ref.endpoint), ref

    def resolve_chain(self, name: str, effort: str | None = None) -> list[Resolved]:
        """`ref_chain`, each member with the endpoint that serves it."""
        return self._served(ref_chain(self.server, name, effort))

    def for_model_chain(self, role: str, models: dict[str, str],
                        efforts: dict[str, str]) -> list[Resolved]:
        """`role_ref_chain`, each member with the endpoint that serves it."""
        return self._served(role_ref_chain(self.server, role, models, efforts))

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
        """The member serving `uncensored_ref_chain`; None means referral is off."""
        chain = uncensored_ref_chain(self.server, models, efforts)
        return failover.pick(self._served(chain)) if chain else None

    def for_system(self) -> Resolved:
        """The member serving the instance's `system_model` — the one model for machine work
        that belongs to no routine.
        """
        if not self.server.system_model:
            raise EndpointError("no system_model configured")
        return failover.pick(self.resolve_chain(self.server.system_model,
                                                self.server.system_effort))
