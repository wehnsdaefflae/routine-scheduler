"""The ENVIRONMENT a jailed subprocess starts with — a util, a script, a `shell` command, a
dependency install, an admission check.

Declared-only: a credential reaches a child only when its callable declares it. What the daemon's
own environment carries is scrubbed by RULE — every key of the secrets store and every name
shaped like a credential (`credential_name`) — and `STRIP_VARS` go unconditionally. Any other
variable goes in without the credentials of the URLs it holds. A VERB-bound
secret is further withheld from every call that does not run that verb (`utils/verbs.py`). This
scoping is independent of the jail and applies in every `sandbox:` mode.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from rsched.permissions.admin import ADMIN_TOKEN_ENV
from rsched.redaction.urlsecret import without_userinfo
from rsched.sandbox import owncode
from rsched.secrets import store
from rsched.utils import calltree, verbs

#: Scrubbed from every jailed subprocess, declared or not. The model keys: a util that needs a
#: model resolves its own credentials and must never bill the orchestrator's account. The SSH
#: agent: a forwarded socket would let any networked util reach hosts outside the machine
#: catalog, around the per-routine binding. The admin token: it lifts the capability gates a
#: run is held to, so no declaration may ask for it.
STRIP_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_KEY", "ANTHROPIC_AUTH_TOKEN",
              "ANTHROPIC_BASE_URL", "ANTHROPIC_CUSTOM_HEADERS",
              "OPENROUTER_KEY", "OPENROUTER_API_KEY", "OPENAI_API_KEY",
              "SSH_AUTH_SOCK", "SSH_AGENT_PID", ADMIN_TOKEN_ENV)

#: What a variable holding a credential is called: one of these words, glued on or not, ending
#: the name or a part of it (`PGPASSWORD`, `MIRROR_SSH_KEY`, `API_TOKEN_2`). Broad on purpose:
#: a harmless variable withheld is a declaration away, a token let through is not taken back.
_CREDENTIAL_WORD = re.compile(
    r"(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|PASS|PWD|PAT|AUTH|API|HASH|CREDENTIAL|COOKIE)"
    r"S?(?:_|$)", re.IGNORECASE)
#: The shell's working directories, which end in such a word and hold none.
_NOT_CREDENTIALS = frozenset({"PWD", "OLDPWD"})

#: The variable Playwright reads to skip its browser garbage collection.
BROWSER_GC_SWITCH = "PLAYWRIGHT_SKIP_BROWSER_GC"
#: The variable uv reads for its cache.
UV_CACHE_VAR = "UV_CACHE_DIR"
#: The variable uv reads for the directory it installs managed Pythons into.
UV_PYTHON_DIR_VAR = "UV_PYTHON_INSTALL_DIR"
#: Where the `gu` dispatcher looks for sibling utils.
LIBRARY_VAR = "GLOBAL_UTILS_HOME"
#: The call's own deadline in seconds, exported so a util or script that waits on something slow
#: can set its timeout INSIDE it and report what it captured, instead of losing the race.
DEADLINE_VAR = "RSCHED_UTIL_TIMEOUT_S"


def with_browser_gc_off(env: dict[str, str]) -> dict[str, str]:
    """`env` with Playwright's browser collection switched off — FORCED, never a default.

    The collection deletes every build no readable installation links to, and inside a jail the
    other environments' installations are not mounted: one jailed install would delete the
    builds every other browser util launches. So no value of the caller's is allowed to win.
    """
    return {**env, BROWSER_GC_SWITCH: "1"}


def uv_python_dir(home: Path) -> str:
    """Where a uv-managed interpreter goes: inside the jails' own uv cache."""
    return str(owncode.jail_uv_dir(home) / "python")


def with_jail_uv(env: dict[str, str]) -> dict[str, str]:
    """`env` with uv pointed at the jails' own cache under the env's HOME — FORCED, since the
    daemon's own value names the cache its packages come from — and its managed Pythons beside it,
    a default a non-empty value wins over.
    """
    home = Path(env.get("HOME") or Path.home())
    return {**env, UV_CACHE_VAR: str(owncode.jail_uv_dir(home)),
            UV_PYTHON_DIR_VAR: env.get(UV_PYTHON_DIR_VAR) or uv_python_dir(home)}


def with_absolute_imports(env: dict[str, str]) -> dict[str, str]:
    """`env` with its PYTHONPATH made absolute and without empty entries: Python reads both kinds
    against the working directory, which a run may write, and `-P` does not prevent it.
    """
    out = dict(env)
    if folders := out.pop("PYTHONPATH", ""):
        kept = [str(Path(entry).absolute()) for entry in folders.split(os.pathsep) if entry]
        if kept:
            out["PYTHONPATH"] = os.pathsep.join(kept)
    return out


def credential_name(name: str) -> bool:
    """Does this variable's NAME say its value is a credential? A rule and not a list, so a
    token the daemon is given tomorrow is withheld from every child without being named here.
    """
    return name not in _NOT_CREDENTIALS and _CREDENTIAL_WORD.search(name) is not None


def _holds_credential(name: str, value: str) -> bool:
    """Is this variable a credential by its name, or does a URL in its value carry one?"""
    return credential_name(name) or without_userinfo(value) != value


def build_environ() -> dict[str, str]:
    """The environment of a dependency INSTALL. A package's build runs its author's code with the
    network open, so it holds what an undeclared call would: no credential.
    """
    return scoped_env(set())


def scoped_env(declared: set[str], extra_secrets: Mapping[str, str] | None = None,
               withhold: set[str] | None = None) -> dict[str, str]:
    """A jailed subprocess's environment: this process's, with ONLY the `declared` credentials.
    One set in the daemon's environment alone, and not in the store, still answers a declaration.
    An undeclared variable whose URL carries a user or password keeps the URL and loses those.

    `extra_secrets` are secrets the engine resolved for this run outside the store (a routine's
    OAuth access tokens, its machine keys); they obey the same rule — injected if declared,
    scrubbed otherwise — and win over a store value of the same name. `withhold` names declared
    vars to scrub anyway: a run's not-granted optional secrets.
    """
    inject = {d.upper() for d in declared} - {w.upper() for w in (withhold or set())}
    env = {k: v if k.upper() in inject else without_userinfo(v) for k, v in os.environ.items()
           if k.upper() in inject or not credential_name(k)}
    for key, value in {**store.load_secrets(), **(extra_secrets or {})}.items():
        if key.upper() in inject:
            env[key] = value
        else:
            env.pop(key, None)
    for key in STRIP_VARS:
        env.pop(key, None)
    return with_absolute_imports(with_jail_uv(with_browser_gc_off(env)))


def daemon_only(declared: set[str]) -> dict[str, str]:
    """The `declared` credentials set in the daemon's environment alone, name → value: no store
    holds them, so no grant decides about them and the declaration itself is what admits them.
    """
    stored = {k.upper() for k in store.load_secrets()}
    wanted = {d.upper() for d in declared} - stored - set(STRIP_VARS)
    return {k: v for k, v in os.environ.items() if k.upper() in wanted and _holds_credential(k, v)}


def injected_secrets(env: Mapping[str, str],
                     extra_secrets: Mapping[str, str] | None = None) -> dict[str, str]:
    """The credentials `scoped_env` actually put into `env`, name → value — what `run_jailed`
    redacts from the command's output.
    """
    keys = set(store.load_secrets()) | set(extra_secrets or {})
    return {k: v for k, v in env.items() if k in keys or _holds_credential(k, v)}


def util_env(home: Path, name: str, extra_secrets: Mapping[str, str] | None = None,
             withhold: set[str] | None = None, args: Sequence[str] = ()) -> dict[str, str]:
    """The environment of one call of util `name` with argv `args`: `scoped_env` over what its
    whole call tree declares, minus the verb-bound secrets this argv may not see.
    """
    verb_withheld, _verb = verbs.withheld_for_verb(home, name, args)
    return scoped_env(calltree.util_needs(home, name).secrets, extra_secrets,
                      set(withhold or set()) | set(verb_withheld))


def add_library_handle(env: dict[str, str], home: Path) -> None:
    """Put the util library on `env`'s PATH and point the `gu` dispatcher at it, so the child
    resolves sibling utils from THIS library.
    """
    env["PATH"] = f"{home}:{env.get('PATH', '')}"
    env[LIBRARY_VAR] = str(home)
