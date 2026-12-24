"""The tokens an instance answers to, given to a config that lacks them at every daemon boot.

There is no install step, so a fresh deploy has no config — and an empty token means auth is
off, an open API on the LAN. Nothing here changes any other line of an existing config.
"""

from __future__ import annotations

import logging
import re
import secrets
from pathlib import Path

import yaml

from rsched.core.paths import atomic_write, config_file, repo_root

log = logging.getLogger(__name__)

#: The two bearer tokens a config carries, primary first.
TOKEN_KEYS = ("token", "routine_token")
#: Placeholders the repo has published for them. The example's current values are read as well;
#: these stay because configs copied from older examples still carry them.
PUBLISHED_PLACEHOLDERS = frozenset({"change-me", "change-me-too"})


def ensure_config() -> bool:
    """Create the config with fresh tokens when it is missing, and give an existing one a fresh
    token wherever it holds none that is a SECRET (`_tokens_to_replace`). True when the whole
    config was generated.
    """
    path = config_file()
    if path.exists():
        text = path.read_text(encoding="utf-8")
        stale = _tokens_to_replace(text)
        if stale:
            atomic_write(path, _with_fresh_tokens(text, stale))
            log.warning("boot: gave %s fresh %s — the old value was missing or a published "
                        "placeholder%s", path, " and ".join(stale),
                        " (read the new console token from the file)" if "token" in stale
                        else "")
        return False
    example = _example_config()
    text = example.read_text(encoding="utf-8") if example.exists() \
        else "bind: 127.0.0.1\nport: 8321\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, _with_fresh_tokens(text, TOKEN_KEYS))
    log.warning("first boot: generated %s with fresh access tokens", path)
    return True


def _example_config() -> Path:
    return repo_root() / "config" / "config.example.yaml"


def _with_fresh_tokens(text: str, keys: list[str] | tuple[str, ...]) -> str:
    """The config text with a new secret on each key's line, whatever the line held; a key with
    no line gains one at the end. Edited as text, so the person's comments survive.
    """
    for key in keys:
        line = f'{key}: "{secrets.token_urlsafe(24)}"'
        text, n = re.subn(rf"(?m)^{key}:.*$", line, text, count=1)
        if not n:
            text = text.rstrip() + f"\n{line}\n"
    return text


def _tokens_to_replace(text: str) -> list[str]:
    """The keys that need a fresh secret: absent, a published placeholder, or a routine token
    equal to the primary, which would make the routine tier no tier at all.

    An explicitly EMPTY value is a choice and stays: it is how the routine tier is switched off.
    A config that does not parse is `load_server_config`'s to report, never this module's to
    rewrite.
    """
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError:
        return []
    if not isinstance(raw, dict):
        return []
    try:
        example = yaml.safe_load(_example_config().read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        example = {}
    known = PUBLISHED_PLACEHOLDERS | {str(example.get(k)) for k in TOKEN_KEYS
                                      if isinstance(example, dict) and example.get(k)}
    out = [k for k in TOKEN_KEYS if k not in raw or str(raw.get(k) or "") in known]
    routine = str(raw.get("routine_token") or "")
    if "routine_token" not in out and routine and routine == str(raw.get("token") or ""):
        out.append("routine_token")
    return out
