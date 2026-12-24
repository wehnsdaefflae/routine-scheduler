"""The decision catalog's entries: the transports and models behind a decide call.

A DECISION model takes evidence and typed questions and returns probabilities over the answers
it was offered — never text. That is a different contract from a chat completion, so it is a
catalog of its own beside `endpoints:`/`models:`: nothing resolving a chat role reaches a
decision model, and nothing asking for a decision reaches a chat model. See
docs/decision-models.md.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, get_args

from pydantic import Field, model_validator

from .lenient import BlankableStr, ConfigModel

if TYPE_CHECKING:
    from .server import ServerConfig

#: The wire protocol. `systemone` is `POST {base}/systemone`: state plus a questions map, and
#: an optional `images` list of data URLs.
DecisionProtocol = Literal["systemone"]
DECISION_PROTOCOLS = get_args(DecisionProtocol)
#: Whether a model is sent images when its own `multimodal` flag is unset. The protocol
#: carries them; the default says what its usual model reads.
DECISION_MEDIA_DEFAULT = {"systemone": False}
#: The secrets-store variable a decision endpoint's key is read from when `key_var` is unset.
DECISION_KEY_VAR_DEFAULTS = {"systemone": "TYPESAFE_API_KEY"}
#: A whole request's ceiling. Generous because a local model on a CPU fallback decides a dozen
#: photos in minutes; a hosted one answers in well under a second.
DEFAULT_DECISION_TIMEOUT_S = 300


class DecisionEndpointConfig(ConfigModel):
    """One decision transport: a protocol, where it is served, and how it authenticates."""

    name: str = ""          # filled from the `decision_endpoints:` mapping key
    protocol: DecisionProtocol
    base_url: BlankableStr = ""
    api_key: BlankableStr = ""
    key_env_file: BlankableStr = ""
    key_var: BlankableStr = ""   # unset → DECISION_KEY_VAR_DEFAULTS[protocol]
    timeout_s: int = Field(DEFAULT_DECISION_TIMEOUT_S, ge=5, le=3600)

    @model_validator(mode="after")
    def _protocol_default_key_var(self) -> DecisionEndpointConfig:
        if not self.key_var:
            self.key_var = DECISION_KEY_VAR_DEFAULTS.get(self.protocol, "")
        return self


class DecisionModelConfig(ConfigModel):
    """One catalog decision model: a provider model id bound to a decision endpoint."""

    name: str = ""          # filled from the `decision_models:` mapping key
    endpoint: str           # which configured decision endpoint serves it
    model: str              # the provider's model id
    multimodal: bool | None = None   # None = the protocol's DECISION_MEDIA_DEFAULT


def multimodal_effective(model: DecisionModelConfig, endpoint: DecisionEndpointConfig | None
                         ) -> bool:
    """Whether this model is sent images: its own flag, else its protocol's default. A model
    whose endpoint is missing is sent nothing (the loader reports the missing endpoint).
    """
    if endpoint is None:
        return False
    if model.multimodal is None:
        return DECISION_MEDIA_DEFAULT[endpoint.protocol]
    return model.multimodal


def decision_problems(cfg: ServerConfig) -> list[str]:
    """What the decision catalog's entries and the two default pointers get wrong about each
    other: a model on an unconfigured endpoint, a default naming no decision model, a media
    default that takes no images.
    """
    problems: list[str] = []
    for name, mc in cfg.decision_models.items():
        if mc.endpoint not in cfg.decision_endpoints:
            problems.append(f"decision_models.{name}: decision endpoint {mc.endpoint!r} is not "
                            "configured")
    for key in ("decision_model", "decision_media_model"):
        value = getattr(cfg, key)
        if value and value not in cfg.decision_models:
            problems.append(f"{key}: {value!r} is not a decision model")
    media = cfg.decision_models.get(cfg.decision_media_model)
    if media is not None and not multimodal_effective(
            media, cfg.decision_endpoints.get(media.endpoint)):
        problems.append(f"decision_media_model: {cfg.decision_media_model!r} does not take "
                        "images")
    return problems
