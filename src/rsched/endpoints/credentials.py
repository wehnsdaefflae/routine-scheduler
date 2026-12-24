"""An endpoint's credential: the ladder a call resolves its key through, the label Settings
shows for it, and the save that would leave an endpoint with none.

The ladder is inline `api_key`, then `key_var` in the secrets store, then `key_var` inside
`key_env_file`. ONE walk (`_walk`) serves the resolver and the label, so what the card shows
cannot drift from what a run does. A label never carries a key value.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rsched.config import KEY_VAR_DEFAULTS
from rsched.core.paths import expand
from rsched.secrets import store as secrets_store

from .base import EndpointError

if TYPE_CHECKING:
    from rsched.config import EndpointConfig


def key_from_env_file(path: str, var: str) -> str | None:
    """`var`'s value in a `KEY=value` file (comments and quotes tolerated), or None."""
    p = expand(path)
    if not p.exists():
        return None
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            if k.strip() == var:
                return v.strip().strip('"').strip("'")
    return None


def _walk(api_key: str, key_var: str, key_env_file: str) -> tuple[str, str]:
    """`(key, rung)` for the first rung that holds one: `inline`, `secret` or `env_file` —
    `("", "none")` when none does.
    """
    if api_key:
        return api_key, "inline"
    if key_var and (key := secrets_store.load_secrets().get(key_var)):
        return key, "secret"
    if key_env_file and (key := key_from_env_file(key_env_file, key_var)):
        return key, "env_file"
    return "", "none"


def resolve_api_key(*, name: str, api_key: str, key_var: str, key_env_file: str,
                    required: bool) -> str:
    """The key a call authenticates with.

    A full miss raises auth-flagged when the endpoint needs a key (`required`) or an env file
    was configured; otherwise it answers "none", the placeholder bearer a keyless local backend
    ignores.
    """
    key, _rung = _walk(api_key, key_var, key_env_file)
    if key:
        return key
    if required or key_env_file:
        raise EndpointError(
            f"{name}: no API key — paste one in Settings, or put "
            f"`{key_var}=...` into {key_env_file}", auth=True)
    return "none"


def api_key_source(*, api_key: str, key_var: str, key_env_file: str) -> dict:
    """Which rung is LIVE for these settings, as the label the Settings card shows.

    `shadowed_secret` flags an inline key that hides a secret also set under `key_var` —
    editing the secret then changes nothing. `env_file_miss` flags a configured env file that
    lacks the key, which the resolver raises on.
    """
    _key, rung = _walk(api_key, key_var, key_env_file)
    if rung == "inline":
        return {"source": "inline", "var": key_var or None,
                "shadowed_secret": bool(key_var and secrets_store.load_secrets().get(key_var))}
    if rung == "secret":
        return {"source": "secret", "var": key_var}
    if key_env_file and key_var:
        if rung == "env_file":
            return {"source": "env_file", "var": key_var, "env_file": key_env_file}
        return {"source": "none", "var": key_var, "env_file": key_env_file,
                "env_file_miss": True}
    return {"source": "none", "var": key_var or None}


def key_source(ep: EndpointConfig) -> dict:
    """`api_key_source` for one chat endpoint, marking a keyless `openai` one as legitimate:
    local backends (Ollama, vLLM) run without a key.
    """
    src = api_key_source(api_key=ep.api_key, key_var=ep.key_var,
                         key_env_file=ep.key_env_file)
    if src["source"] == "none" and ep.kind == "openai":
        src["keyless_ok"] = True
    return src


def resolve_inline_key(spec: dict, prev: dict, *, submitted: set[str],
                       api_key: str | None) -> None:
    """Apply a submitted `api_key` field to `spec` in place — a three-state read.

    The editor submits the field blank on every unrelated edit, so BLANK and ABSENT both keep
    the stored key; only an EXPLICIT null removes it (so a `key_var` secret takes over). A dump
    cannot tell those apart, so the caller passes the fields that were `submitted` and the raw
    attribute.
    """
    if "api_key" in submitted and api_key is None:
        spec.pop("api_key", None)
        return
    if not spec.get("api_key") and prev.get("api_key"):
        spec["api_key"] = prev["api_key"]


def _triple(spec: dict) -> tuple[str, str, str]:
    """A stored spec's `(api_key, key_var, key_env_file)` as the LOADER reads it: an unset
    `key_var` is the endpoint kind's default, so omitting it and spelling the default out
    compare equal.
    """
    kind = spec.get("kind", "")
    return (spec.get("api_key") or "",
            spec.get("key_var") or KEY_VAR_DEFAULTS.get(kind, ""),
            spec.get("key_env_file") or "")


def credential_problem(name: str, spec: dict, prev: dict) -> str | None:
    """The refusal for a save that would leave endpoint `name` with no credential it can
    resolve, or None when the save may proceed.

    Refused only when BOTH hold: no rung resolves after the save, and the save changed the
    triple. An endpoint already keyless stays editable — a local backend, or one added before
    its key exists. The RESULT is judged, not the submitted `key_var`: an inline key over an
    unheld `key_var` resolves, and clearing that inline key is what is refused. `prev` is read
    at its own kind (a kind switch moves the default `key_var`); a new endpoint at the submitted
    one, so adding it with no credential field is "not given a key yet".
    """
    inline, var, env_file = _triple(spec)
    after = api_key_source(api_key=inline, key_var=var, key_env_file=env_file)
    unchanged = _triple(spec) == _triple(prev or {"kind": spec.get("kind", "")})
    if after["source"] != "none" or unchanged:
        return None
    where = "is not in the Secrets store"
    if after.get("env_file_miss"):
        where = f"is in neither the Secrets store nor {after['env_file']}"
    return (f"{name!r} would be left with no credential: no inline api_key, "
            f"and {var!r} {where}. Add the secret in "
            f"Settings → Secrets first, or leave the inline key in place.")
