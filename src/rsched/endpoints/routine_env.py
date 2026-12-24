"""Which model endpoints a routine's utils may use — the engine's knowledge, injected per run.

Two pairs of env vars reach a util that DECLARES them: `RSCHED_LLM` / `RSCHED_DECISIONS` carry
non-secret metadata (every configured endpoint, the catalog, and what each of the routine's
roles resolves to), `RSCHED_LLM_KEYS` / `RSCHED_DECISIONS_KEYS` the api keys. Keys ride ONLY for
the endpoints the routine's own roles resolve to: any other key stays behind its own secret
grant. Without this a util must hardcode a provider, and a routine configured for a local model
could ship private data to a cloud one.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

from rsched.config.base import DECISION_ROLES, role_default_model, uncensored_model

from .base import EndpointError
from .credentials import resolve_api_key

if TYPE_CHECKING:
    from rsched.config import EndpointConfig, ServerConfig
    from rsched.config.decisions import DecisionEndpointConfig

log = logging.getLogger("rsched.endpoints.routine_env")

LLM_VAR = "RSCHED_LLM"                        # chat endpoints: metadata
LLM_KEYS_VAR = "RSCHED_LLM_KEYS"              # chat endpoints: {endpoint name: api key}
DECISIONS_VAR = "RSCHED_DECISIONS"            # the decision catalog: metadata
DECISIONS_KEYS_VAR = "RSCHED_DECISIONS_KEYS"  # the decision catalog: {endpoint name: api key}

#: The chat roles a util may send work to. `supervisor` is deliberately absent: it is the
#: escalation ladder's overseer, and a util has no business sending work to it.
ROLES = ("main", "tool_call", "uncensored")


def llm_env_vars() -> set[str]:
    """The four injected var names. They are assembled from the instance's config, never set by
    the user, so the Settings "needed secrets" list must not prompt for them.
    """
    return {LLM_VAR, LLM_KEYS_VAR, DECISIONS_VAR, DECISIONS_KEYS_VAR}


def _key(cfg: EndpointConfig | DecisionEndpointConfig, what: str) -> str:
    """One endpoint's api key through the shared ladder, or "" when it has none. Never raises:
    a configured env file that lost its key is a warning for the operator, not a failed util
    call — and "none", the placeholder a keyless backend ignores, is not a key either.
    """
    try:
        key = resolve_api_key(name=cfg.name, api_key=cfg.api_key, key_var=cfg.key_var,
                              key_env_file=cfg.key_env_file, required=False)
    except EndpointError as exc:
        log.warning("%s key: %s", what, exc)
        return ""
    return "" if key == "none" else key


def _env(meta_var: str, meta: dict, keys_var: str, keys: dict[str, str]) -> dict[str, str]:
    return {meta_var: json.dumps(meta, separators=(",", ":")),
            keys_var: json.dumps(keys, separators=(",", ":"))}


def role_endpoints(models: dict[str, str], server: ServerConfig) -> dict[str, dict | None]:
    """Each chat role → the catalog name, endpoint and provider model id it resolves to, or
    None for a role that resolves to nothing: an `uncensored` that is off, or a name whose
    model or endpoint is gone. That one is a warning and stays None — a util's default going
    missing must be visible, never substituted.
    """
    out: dict[str, dict | None] = {}
    for role in ROLES:
        name = (uncensored_model(server, models) if role == "uncensored"
                else models.get(role) or role_default_model(server, role)[0])
        if not name:
            out[role] = None
            continue
        mc = server.models.get(name)
        if mc is None or mc.endpoint not in server.endpoints:
            log.warning("role %r names model %r, which resolves to no configured endpoint",
                        role, name)
            out[role] = None
            continue
        out[role] = {"catalog": name, "endpoint": mc.endpoint, "model": mc.model}
    return out


def llm_env_for_routine(slug: str, models: dict[str, str],
                        server: ServerConfig) -> dict[str, str]:
    """The chat pair for one routine. The metadata always carries every configured endpoint,
    the catalog by name (so a util can honour a `model` override; an entry whose endpoint is
    not configured is left out) and the role map — so a util can tell "my routine has no
    uncensored model" from "I was told nothing".
    """
    roles = role_endpoints(models or {}, server)
    keyed = {r["endpoint"] for r in roles.values() if r}
    keys: dict[str, str] = {}
    endpoints: dict[str, dict] = {}
    for name, cfg in sorted((server.endpoints or {}).items()):
        key = _key(cfg, "endpoint")
        endpoints[name] = {"name": name, "kind": cfg.kind, "base_url": cfg.base_url,
                           "key_var": cfg.key_var, "has_key": bool(key)}
        if key and name in keyed:
            keys[name] = key
    catalog = {name: {"endpoint": mc.endpoint, "model": mc.model}
               for name, mc in sorted((server.models or {}).items())
               if mc.endpoint in (server.endpoints or {})}
    meta = {"routine": slug, "default": "tool_call", "roles": roles, "endpoints": endpoints,
            "models": catalog}
    return _env(LLM_VAR, meta, LLM_KEYS_VAR, keys)


def decision_roles(models: dict[str, str], server: ServerConfig) -> dict[str, dict | None]:
    """Each decision role → the catalog entry it resolves to, or None: the role's own binding,
    else the instance default for that role. A name the catalog no longer carries is a warning
    and stays None, never substituted.
    """
    out: dict[str, dict | None] = {}
    defaults = {"decision": server.decision_model,
                "decision_media": server.decision_media_model}
    for role in DECISION_ROLES:
        name = (models or {}).get(role) or defaults.get(role) or ""
        if not name:
            out[role] = None
            continue
        mc = (server.decision_models or {}).get(name)
        if mc is None or mc.endpoint not in (server.decision_endpoints or {}):
            log.warning("decision role %r names model %r, which resolves to no configured "
                        "decision endpoint", role, name)
            out[role] = None
            continue
        out[role] = {"catalog": name, "endpoint": mc.endpoint, "model": mc.model,
                     "protocol": server.decision_endpoints[mc.endpoint].protocol}
    return out


def decision_env_for_routine(slug: str, models: dict[str, str],
                             server: ServerConfig) -> dict[str, str]:
    """The decision pair for one routine, shaped like the chat pair. Each endpoint's PROTOCOL
    rides the metadata, so a util sends the right wire body or refuses clearly instead of
    discovering the protocol by failing.
    """
    roles = decision_roles(models or {}, server)
    keyed = {r["endpoint"] for r in roles.values() if r}
    keys: dict[str, str] = {}
    endpoints: dict[str, dict] = {}
    for name, cfg in sorted((server.decision_endpoints or {}).items()):
        key = _key(cfg, "decision endpoint")
        endpoints[name] = {"name": name, "protocol": cfg.protocol,
                           "base_url": cfg.base_url, "key_var": cfg.key_var,
                           "has_key": bool(key), "timeout_s": cfg.timeout_s}
        if key and name in keyed:
            keys[name] = key
    catalog = {name: {"endpoint": mc.endpoint, "model": mc.model}
               for name, mc in sorted((server.decision_models or {}).items())}
    meta = {"routine": slug, "default": "decision", "roles": roles,
            "endpoints": endpoints, "models": catalog}
    return _env(DECISIONS_VAR, meta, DECISIONS_KEYS_VAR, keys)
