"""The model catalog's entries — the endpoints that transport completions, the gateways in
front of them, and the catalog models bound to an endpoint — with their vocabulary, and the
resolved handle a run holds.

An endpoint is a stateless HTTP transport; subscription authentication lives in the proxy.
Routines and the server name a catalog model by its NAME, never by a provider id.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, get_args

from pydantic import Field, model_validator

from .lenient import BlankableStr, ConfigModel

EndpointKind = Literal["openai", "anthropic"]
SchemaMode = Literal["json_schema", "none"]
ENDPOINT_KINDS = get_args(EndpointKind)
#: Kinds whose models take images by construction, so a catalog model on one defaults to
#: native image/PDF input. `openai` varies per model, so it defaults off and the catalog
#: model says so itself (`ModelConfig.multimodal`).
NATIVE_MM_KINDS = {"anthropic"}
#: The secrets-store variable an endpoint's key is read from when `key_var` is unset. Per
#: KIND: an openai endpoint must never default to the Anthropic key.
KEY_VAR_DEFAULTS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
#: The output cap a resolved model falls back to when neither it nor its endpoint sets one.
#: Generous: a reasoning model needs room to think AND answer.
DEFAULT_MODEL_MAX_TOKENS = 16_384
#: The context window an endpoint lends a catalog model that neither sets one nor has one
#: discovered from its provider (endpoints/catalog/limits.py) — the floor of that chain.
DEFAULT_CONTEXT_TOKENS = 25_000


class GatewayConfig(ConfigModel):
    """A ROUTING gateway in front of one or more endpoints (an Otari stack): which provider
    each model name it serves is routed to, so discovery sizes a model by its ROUTE and never
    by the model's public figure (endpoints/catalog/routes.py).
    """

    name: str = ""  # filled from the `gateways:` mapping key
    # The gateway's own routing config (Otari's `config.yml`), read at each limits refresh —
    # its alias API needs the master key, which no routine-side credential should hold.
    routes_file: BlankableStr = ""
    # For a provider that is a subscription login: the plan groups it signs in with
    # (`cliproxy: [claude, antigravity]`). A route's window depends on the plan, and nothing
    # on the wire says which plan a login holds.
    plans: dict[str, list[str]] = Field(default_factory=dict)


class EndpointConfig(ConfigModel):
    """One configured model transport (docs/endpoints.md is the setup guide)."""

    name: str = ""  # filled from the `endpoints:` mapping key
    kind: EndpointKind
    base_url: BlankableStr = ""
    api_key: BlankableStr = ""
    key_env_file: BlankableStr = ""
    key_var: BlankableStr = ""  # unset → the endpoint kind's KEY_VAR_DEFAULTS entry
    schema_mode: SchemaMode = "json_schema"  # openai kind only
    # anthropic kind only: how the action tool is offered. `auto` lets a configured effort
    # and the model's thinking reach it; `forced` is for models validated only on the forced
    # route, and strips both (endpoints/wire/anthropic_api.py).
    tool_choice: Literal["auto", "forced"] = "auto"
    # DEFAULTS a catalog model inherits when it leaves the field unset. They sit BELOW the
    # figure the provider reports (endpoints/catalog/limits.py); a per-model value wins over
    # both. context_tokens is the full input + output window.
    context_tokens: int = DEFAULT_CONTEXT_TOKENS
    temperature: float | None = None
    max_tokens: int | None = None   # None → DEFAULT_MODEL_MAX_TOKENS at resolve time
    # openai kind only: merged verbatim into every request body — where aggregator routing
    # lives (OpenRouter `{"provider": {"ignore": [...]}}`).
    extra_body: dict = Field(default_factory=dict)
    # The `gateways:` entry this endpoint reaches models through, or blank. Set, the model
    # ids here are the gateway's names and are sized by the route each resolves to.
    gateway: BlankableStr = ""

    @model_validator(mode="after")
    def _kind_default_key_var(self) -> EndpointConfig:
        if not self.key_var:
            self.key_var = KEY_VAR_DEFAULTS.get(self.kind, "")
        return self


class ModelConfig(ConfigModel):
    """One catalog model: a provider model id BOUND to a configured endpoint, plus its own
    attributes — one endpoint serves many models, so multimodality, window and temperature
    belong here. A None attribute inherits the serving endpoint's default. Reasoning effort is
    not here: it is chosen where the model is used, so one entry serves every level.
    """

    name: str = ""  # filled from the `models:` mapping key
    endpoint: str   # which configured endpoint transports this model
    model: str      # the provider's model id (e.g. "openai/gpt-4o")
    # None = inherit the endpoint kind's default (NATIVE_MM_KINDS).
    multimodal: bool | None = None
    # The two time-based modalities are plain opt-ins with no kind default: on one endpoint
    # one model takes audio and the next does not. The serving adapter still has to carry the
    # wire (endpoints/media_types.supports_media_type ANDs the two).
    audio: bool = False
    video: bool = False
    # None = discover the provider window, then inherit the endpoint default.
    context_tokens: int | None = None
    # None = inherit the endpoint's default. A current Claude model rejects one and drops it
    # on a degraded retry — a wasted round trip per turn; steer with the role's effort.
    temperature: float | None = None
    # Requested OUTPUT cap per completion. None = the route's published output maximum
    # (endpoints/catalog/limits.py), then the endpoint's, then DEFAULT_MODEL_MAX_TOKENS.
    max_tokens: int | None = None
    # Ordered failover chain: catalog model NAMES tried in order when this model fails hard.
    # Transitive and breadth-first (`server.chain_names`, endpoints/failover.py).
    fallbacks: list[str] = Field(default_factory=list)
    # When to use this model, in one line, for a run choosing one from a catalog of names.
    # ADVICE: nothing in the engine reads it to decide anything, and unset prints nothing.
    note: BlankableStr = ""


@dataclass
class ModelRef:
    """A RESOLVED model handle, built by `EndpointRegistry` from a catalog entry and its
    endpoint: the provider model id plus every per-model attribute a run needs, each
    inheritance already applied.
    """

    endpoint: str
    model: str
    effort: str | None = None
    # the master media gate; `audio`/`video` say which time-based modalities ride on top
    multimodal: bool = False
    audio: bool = False
    video: bool = False
    context_tokens: int = DEFAULT_CONTEXT_TOKENS
    temperature: float | None = None
    max_tokens: int = DEFAULT_MODEL_MAX_TOKENS
    name: str = ""  # the catalog name it was resolved from
