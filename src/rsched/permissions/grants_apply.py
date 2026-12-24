"""Writing a FOREVER grant decision into routine.yaml — what an allow-forever or deny-forever
click on an access request does.

Every write records an explicit user decision. A deny is one `grants:` false row per entity;
an allow lands in the entity's NATIVE key — through the raise-then-floor cascade for a
capability, as a `grants:` true row for a secret, which has no native key. Each decision is
filed in the config change log. The engine never writes this file: a run's one-time grants
live in memory.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import HTTPException

from rsched.config import changelog
from rsched.config.routine import record_grants
from rsched.connections import store as oauth_store
from rsched.core.paths import atomic_write_yaml, read_yaml

from . import entities
from .capabilities import (
    DEFAULT_KIND_SOURCE,
    REMINDER_LEVELS,
    RUN_HISTORY_LEVELS,
    capabilities_for,
    floor_capabilities,
    normalize_capabilities,
    split_util_verb,
)

#: The routine.yaml keys a grant decision can move — what the change log compares.
_AUTHORITY_KEYS = ("permissions", "capabilities", "machines", "fs_read_roots", "fs_write_roots",
                   "grants")


def resolve_account(provider: str) -> str:
    """The single connected account for a provider. A connection is requestable only while
    exactly one exists; this guards accounts changing between the ask and the click.
    """
    accounts = sorted({str(c.get("account")) for c in oauth_store.list_connections()
                       if c.get("provider") == provider})
    if len(accounts) != 1:
        raise HTTPException(409, f"{provider}: expected exactly one connected account, "
                                 f"found {len(accounts)} — bind the account on the "
                                 "routine page instead")
    return accounts[0]


def _library_requires(server: Any) -> dict[str, dict]:
    # deferred: the library package imports this one
    from rsched.library import library_reads

    return library_reads.requires(server.permissions_home)


def _covering_docs(server: Any, cls: str, name: str) -> list[str]:
    """The permission doc whose `requires:` covers this capability entity — one is enough to
    carry it through the floor. For a gated kind no library doc names, its canonical source.
    """
    bare, verb = split_util_verb(name)

    def covers(entry: str) -> bool:
        # a bare request is covered by any reservation of the util; a verb request only by
        # one reserving the whole util or exactly that verb
        e_bare, e_verb = split_util_verb(entry)
        return e_bare == bare and (not verb or not e_verb or e_verb == verb)

    docs = []
    for slug, req in _library_requires(server).items():
        if ((cls == "action" and name in (req.get("actions") or []))
                or (cls == "util" and any(covers(e) for e in req.get("utils") or []))):
            docs.append(slug)
    if not docs and cls == "action":
        docs = [DEFAULT_KIND_SOURCE.get(name, "util-authoring")]
    return sorted(docs)[:1]


def _apply_capability(server: Any, raw: dict, cls: str, name: str) -> None:
    """Fold one capability entity into the two permission layers of `raw`: activate a covering
    conduct doc, add the capability, then floor — so the saved mapping never contradicts the
    held permissions. A `runs` / `reminders` level is a setting and is written as itself.
    """
    base, _ = normalize_capabilities(raw.get("capabilities"))
    if cls in ("runs", "reminders"):
        levels = RUN_HISTORY_LEVELS if cls == "runs" else REMINDER_LEVELS
        current = base.get(cls) or "none"
        if levels.index(name) > levels.index(current):
            base[cls] = name
        raw["capabilities"] = base
        return
    docs = _covering_docs(server, cls, name)
    if not docs:
        raise HTTPException(409, f"no permission doc in the library covers {cls}:{name} "
                                 "— add a `requires:` entry to a conduct doc first "
                                 "(Library → Permissions)")
    active = [str(p) for p in raw.get("permissions") or []]
    active += [d for d in docs if d not in active]
    lib = _library_requires(server)
    if cls == "action":
        base["actions"] = [*base.get("actions", []), name]
    elif cls == "util":
        # granted at the grain the covering doc reserves: a doc reserving only `gmail:send`
        # is satisfied by that verb entry, and a bare `gmail` would not survive its floor
        bare = split_util_verb(name)[0]
        reserved = [u for u in lib.get(docs[0], {}).get("utils") or []
                    if split_util_verb(u)[0] == bare]
        wanted = [name] if name in reserved or bare in reserved else reserved
        base["utils"] = [*base.get("utils", []), *wanted]
    raw["permissions"] = active
    if cls == "util":
        # A decision about ONE util adds the named util only: the covering doc is activated,
        # its sibling utils stay off, each requestable on its own. The raise would grant the
        # doc's whole class, which only the permission editor — where the class is shown —
        # may do.
        raw["capabilities"] = floor_capabilities(active, lib, base)
    else:
        raised = capabilities_for(active, lib, base)
        # likewise: a doc activated earlier for one narrowly granted util keeps covering
        # only that util
        raised["utils"] = base.get("utils", [])
        raw["capabilities"] = floor_capabilities(active, lib, raised)


def _grant_rows(routine_dir: Path) -> dict:
    """The routine's `grants:` rows as they stand on disk — read around a `record_grants`
    write, which owns its own read-modify-write, so the change log can name both sides.
    """
    raw = read_yaml(routine_dir / "routine.yaml", {})
    rows = raw.get("grants") if isinstance(raw, dict) else None
    return dict(rows) if isinstance(rows, dict) else {}


def apply_forever(server: Any, routine_dir: Path, ids: list[str],
                  decision: str) -> dict[str, str]:
    """Write one forever-decision over `ids` into routine.yaml, and file it in the config
    change log. Returns the extra fields the answer file should carry (a connection grant's
    resolved account).
    """
    if decision == "deny_forever":
        rows = dict.fromkeys(ids, False)
        was = _grant_rows(routine_dir)
        record_grants(routine_dir, rows)
        changelog.record_grant_decision(routine_dir, was, _grant_rows(routine_dir), rows)
        return {}
    path = routine_dir / "routine.yaml"
    raw = read_yaml(path, {})
    if not isinstance(raw, dict):
        raise HTTPException(500, f"{path}: expected a mapping at top level")
    before = dict(raw)       # copied now: the appliers below edit `raw` in place
    extra: dict[str, str] = {}
    grant_rows: dict[str, bool] = {}
    for eid in ids:
        cls, _, name = eid.partition(":")
        if cls in entities.NO_FOREVER_CLASSES:
            raise HTTPException(400, "recreating a deleted util is granted per run "
                                     "only (allow now) — a fresh deletion must always "
                                     "outrank an old grant")
        if cls == "secret":
            grant_rows[eid] = True
        elif cls == "connection":
            account = resolve_account(name)
            raw["connections"] = {**(raw.get("connections") or {}), name: account}
            extra["account"] = account
        elif cls == "machine":
            bound = list(raw.get("machines") or [])
            if name not in bound:
                raw["machines"] = [*bound, name]
        elif cls in ("fs-read", "fs-write"):
            key = "fs_read_roots" if cls == "fs-read" else "fs_write_roots"
            roots = [str(r) for r in raw.get(key) or []]
            if name not in roots:
                raw[key] = [*roots, name]
        else:   # action / util — the two-layer cascade; runs / reminders — a setting
            _apply_capability(server, raw, cls, name)
    atomic_write_yaml(path, raw)
    if grant_rows:
        record_grants(routine_dir, grant_rows)   # the ONE writer for grants: rows
    # `record_grants` wrote its rows to disk, not into `raw`: the log's AFTER reads them back
    after = {**raw, "grants": _grant_rows(routine_dir)} if grant_rows else raw
    # the home is the dir's parent: `server` is duck-typed and need not carry routines_home
    changelog.record(routine_dir.parent, routine_dir.name,
                     fields=sorted(k for k in _AUTHORITY_KEYS
                                   if after.get(k) != before.get(k)),
                     before=before, after=after, via="grant apply",
                     message=f"{decision} {', '.join(sorted(ids))}")
    return extra
