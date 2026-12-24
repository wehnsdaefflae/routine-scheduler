"""Can this run ask for THAT? — the check an access request passes before it is filed.

A request for something malformed, already held, already declined or not there never reaches
the Decisions page: each gets its own teaching refusal inside the schema-retry cycle, naming
the way out. Existence is judged against the LIVE vocabularies — the library's reservations,
the provider registry, the machine catalog, the secrets store — never a snapshot.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from rsched.connections import providers
from rsched.connections import store as oauth_store
from rsched.core.paths import within
from rsched.engine.actions.actionschema import KINDS
from rsched.secrets import secrets as secret_store
from rsched.utils import utils_lib

from . import entities, fsroots
from .capabilities import (
    CAPABILITY_ACTIONS,
    GATED_KINDS,
    REMINDER_LEVELS,
    RUN_HISTORY_LEVELS,
    split_util_verb,
)

_DECLINED = ("denied_forever", "denied_now")


def request_ids(action: dict) -> list[str]:
    """The `request` field as a list of ids. A model sends one; an engine-made ask may carry
    several, and one decision then covers them all.

    A well-shaped id comes back CANONICAL (`entities.parse_entity`), so the pending record,
    the config write and the run overlay all speak the same id; a malformed one passes through
    raw for `request_denial` to teach.
    """
    raw = action.get("request")
    if not raw:
        return []
    ids = [str(r) for r in raw] if isinstance(raw, list) else [str(raw)]
    return [f"{p[0]}:{p[1]}" if (p := entities.parse_entity(rid)) else rid for rid in ids]


def request_denial(loop: Any, action: dict) -> list[str]:
    """Why this access request may not be filed — empty when it may. Each problem names the
    way out, never a bare rejection. `loop` is the turn loop: its `ctx` and its `grants`.
    """
    if action.get("kind") != "ask_user" or not action.get("request"):
        return []
    if loop.ctx.depth > 0:
        return [("sub-workflows cannot request access — name the need in your finish "
                 "summary so the top-level run can request it")]
    problems: list[str] = []
    for raw in request_ids(action):
        parsed = entities.parse_entity(raw)
        if parsed is None:
            problems.append(_malformed(raw))
            continue
        cls, name = parsed
        eid = f"{cls}:{name}"
        g = loop.grants
        state = g.entity_state(eid) if g is not None else "undecided"
        if state in _DECLINED:
            problems.append(g.request_route(eid))
        elif state == "granted_now":
            problems.append(f"{eid} is already granted for this run — use it directly "
                            "instead of re-requesting")
        else:
            problems.extend(_CHECKS[cls](loop, cls, name, eid))
    return problems


def _malformed(raw: str) -> str:
    """What an id that is no grant entity is told. A real action kind that is not gateable
    gets its own sentence: the generic one lists "action" as a valid class.
    """
    cls, _, name = raw.partition(":")
    name = name.strip()
    if cls == "action" and name in KINDS and name not in GATED_KINDS:
        return (f"request: the {name!r} action kind exists but is not grantable "
                f"per-routine — the requestable action kinds are "
                f'{", ".join(CAPABILITY_ACTIONS)}. {name!r} is wired to the run kind '
                "(e.g. conversation-only), so no grant can switch it on here — "
                "raise the need in a report or a plain ask_user instead")
    return (f'request: {raw!r} is not a grant-entity id — use "<class>:<name>" with '
            f'class one of {", ".join(entities.CLASSES)} (e.g. "util:discord", '
            f'"fs-write:~/project", "secret:FOO_KEY", "machine:gpu-box", '
            f'"recreate:util-slug")')


# --- is this undecided entity requestable here? one check per class: [] = yes ---------------

def _action(loop: Any, _cls: str, name: str, eid: str) -> list[str]:
    g = loop.grants
    # asked of the capability TOKEN, not the kind: `allows_kind("write_util")` is true when
    # either half of util authoring is held, which would dead-end a request for the other
    if g is None or g.admin or name in g.actions:
        return [(f"{eid} is already enabled for this routine — use the {name} action "
                 "directly")]
    if name not in CAPABILITY_ACTIONS:
        # gated yet STRUCTURAL (`detach`): no grant can switch it on, so asking would cost the
        # user a click for nothing
        return [str(g.deny({"kind": name}))]
    return []


def _util(loop: Any, _cls: str, name: str, eid: str) -> list[str]:
    g = loop.grants
    bare, verb = split_util_verb(name)
    if g is not None:
        broad = f"util:{bare}"
        if verb and g.entity_state(broad) in _DECLINED:
            return [g.request_route(broad)]
        if name in g.utils or bare in g.utils:
            return [f"{eid} is already enabled — call the util directly"]
    if g is None or not (bare in g.gated_utils or bare in g.gated_verbs):
        if utils_lib.exists(loop.ctx.server.libraries_home, bare):
            return [(f"util {name!r} is not reserved — every routine may call it; no "
                     "request needed")]
        return [(f"no util {name!r} exists — there is nothing to unlock; create it "
                 "with write_util (or request action:write_util if that is off)")]
    return []


def _secret(loop: Any, _cls: str, name: str, eid: str) -> list[str]:
    if (loop.ctx.routine.grants or {}).get(eid) is True:
        return [f"{eid} is already exposed to this routine — call the util directly"]
    if name not in secret_store.load_secrets():
        return [(f"secret {name} is not provisioned in the central store — a grant "
                 "cannot conjure it; ask the user in prose (deferred ask_user) to add "
                 "it under Settings → Secrets first")]
    return []


def _connection(loop: Any, _cls: str, name: str, eid: str) -> list[str]:
    if name not in providers.PROVIDERS:
        return [(f"unknown connection provider {name!r} — known providers: "
                 f"{', '.join(sorted(providers.PROVIDERS))}")]
    if (loop.ctx.routine.connections or {}).get(name):
        return [(f"{eid} is already bound to this routine — its token is injected "
                 "into any util that declares it")]
    accounts = [c["account"] for c in oauth_store.list_connections()
                if c.get("provider") == name]
    if not accounts:
        return [(f"no {name} account is connected on this instance — ask the user in "
                 "prose (deferred ask_user) to connect one under Settings → "
                 "Connections first")]
    if len(accounts) > 1:
        return [(f"several {name} accounts are connected ({', '.join(sorted(accounts))}) "
                 "— the account choice is the user's: ask in prose (deferred ask_user) "
                 "naming the purpose, so they bind the right one on the routine page")]
    return []


def _machine(loop: Any, _cls: str, name: str, eid: str) -> list[str]:
    catalog = loop.ctx.server.machines
    if name not in catalog:
        known = ", ".join(sorted(catalog)) or "(none defined)"
        return [(f"no machine {name!r} in the instance catalog — known machines: "
                 f"{known}; ask the user in prose to add it under Settings → Machines")]
    if name in (loop.ctx.routine.machines or []):
        return [(f"{eid} is already bound to this routine — act on it with the "
                 "`remote` util")]
    return []


def _fs_root(loop: Any, cls: str, name: str, eid: str) -> list[str]:
    cfg = loop.ctx.routine
    if fsroots.never_grantable_fs(name):
        return [(f"{eid} covers an instance credential store — never grantable, to "
                 "any routine, by design")]
    target = Path(name)
    if within(cfg.dir, target) or target == cfg.dir:
        return [(f"{eid} lies inside your own working directory — already fully "
                 "readable and writable")]
    roots = cfg.fs_read_roots if cls == "fs-read" else cfg.fs_write_roots
    if any(within(root, target) or target == root for root in roots or []):
        return [(f"{eid} is already covered by this routine's "
                 f"{'read' if cls == 'fs-read' else 'write'} roots — use it directly")]
    return []


def _runs(loop: Any, _cls: str, name: str, eid: str) -> list[str]:
    current = loop.grants.run_history if loop.grants is not None else "none"
    if RUN_HISTORY_LEVELS.index(current) >= RUN_HISTORY_LEVELS.index(name):
        return [(f"previous-run access at depth {current!r} already covers "
                 f"{eid} — read runs/ directly")]
    return []


def _reminders(loop: Any, _cls: str, name: str, eid: str) -> list[str]:
    current = loop.grants.reminders if loop.grants is not None else "none"
    if REMINDER_LEVELS.index(current) >= REMINDER_LEVELS.index(name):
        return [(f"the reminder layer is already at {current!r}, which covers {eid} — "
                 "use the `remind` field directly")]
    return []


def _recreate(loop: Any, _cls: str, name: str, _eid: str) -> list[str]:
    """Meaningful only for a slug that existed and was deleted by the user."""
    home = loop.ctx.server.libraries_home
    if utils_lib.exists(home, name):
        return [f"util {name!r} exists — nothing to recreate; revise it with write_util"]
    if not utils_lib.was_deleted(home, name):
        return [(f"util {name!r} never existed — no unlock needed; create it with "
                 "write_util directly")]
    return []


_CHECKS: dict[str, Callable[[Any, str, str, str], list[str]]] = {
    "action": _action, "util": _util, "secret": _secret, "connection": _connection,
    "machine": _machine, "fs-read": _fs_root, "fs-write": _fs_root, "runs": _runs,
    "reminders": _reminders, "recreate": _recreate,
}
