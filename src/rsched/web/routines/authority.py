"""What a routine or a conversation is allowed and bound to: its permission docs, the
capabilities under them, and its general rules.

Both homes save through these functions. The two permission layers are always written together,
so a saved capability mapping can never contradict the docs held.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import HTTPException, Request
from pydantic import BaseModel

from rsched.config import ServerConfig
from rsched.core.ids import now_iso
from rsched.library import reads
from rsched.library import rules as rules_mod
from rsched.permissions.capabilities import (
    CAPABILITY_ACTIONS,
    EMPTY_CAPABILITIES,
    capabilities_for,
    floor_capabilities,
    normalize_capabilities,
)
from rsched.permissions.declarations import library_requires

from .config_write import commit_config
from .live_signal import merge_control


def permission_layers_detail(server: ServerConfig, held_docs: list[str], held_caps: dict, *,
                             routine_only: list[str] | None = None) -> tuple[list[dict], dict]:
    """The two permission layers as a detail payload carries them: every library doc as a toggle
    row (`routine_only` marks the ones a conversation greys out), and the capabilities mapping
    with its vocabulary.
    """
    docs = reads.docs(server.permissions_home)
    held = set(held_docs)
    permissions = [{"slug": p["slug"], "summary": p["summary"], "effect": p["effect"],
                    "title": p["title"],
                    "requires": p["requires"], "active": p["slug"] in held,
                    **({"routine_only": p["slug"] in routine_only}
                       if routine_only is not None else {})}
                   for p in docs]
    reservable = sorted({u for p in docs for u in (p["requires"].get("utils") or [])}
                        | set(held_caps.get("utils") or []))
    capabilities = {"active": {**EMPTY_CAPABILITIES, **held_caps},
                    "vocabulary": {"actions": list(CAPABILITY_ACTIONS), "utils": reservable}}
    return permissions, capabilities


class PermissionsBody(BaseModel):
    active: list[str]
    capabilities: dict | None = None   # omitted → keep the current mapping as base


def resolve_permission_layers(server: ServerConfig, body: PermissionsBody,
                              current: dict) -> tuple[list[str], dict]:
    """The (docs, capabilities) one permissions save comes to. Unknown docs are dropped and a
    junk mapping is a 422; the mapping is then raised to cover every held doc's requires and
    floored back to them, so a gated ability exists only as the means of a held permission.
    """
    available = set(reads.doc_slugs(server.permissions_home))
    active = [p for p in body.active if p in available]
    base, problems = normalize_capabilities(
        body.capabilities if body.capabilities is not None else current)
    if body.capabilities is not None and problems:
        raise HTTPException(422, "; ".join(problems))
    lib = library_requires(server.permissions_home)
    return active, floor_capabilities(active, lib, capabilities_for(active, lib, base))


class RulesBody(BaseModel):
    add: list[str] = []
    remove: list[str] = []
    # Also withdraw the unbound rules' TEXT from a live run's context, not just their authority.
    # It rewrites the messages carrying it, which invalidates the provider's prompt cache from
    # that point on, so it is opt-in.
    erase: bool = False


def apply_rule_edit(request: Request, routine_dir: Path, body: RulesBody,
                    run_dir: Path | None) -> dict:
    """Bind and unbind general rules, and tell the live run in `run_dir` if there is one.

    Not guarded by an active run: no run writes routine.yaml, so the web is its only writer. A
    live run's prompt is immutable, so it hears of an added rule by its prose appended, and of a
    dropped one by a note that it no longer binds (or by a tombstone, with `erase`).
    """
    server = request.app.state.server
    try:
        added, removed = rules_mod.apply_changes(server.rules_home, routine_dir,
                                                 body.add, body.remove)
    except KeyError as exc:
        raise HTTPException(400, f"unknown rule: {exc.args[0]!r}") from exc
    held = rules_mod.current_rules(routine_dir)
    if not added and not removed:
        return {"ok": True, "added": [], "removed": [], "rules": held}
    commit_config(server, routine_dir, f"rules via web (+{len(added)}/-{len(removed)})")
    live = run_dir is not None
    if run_dir is not None:
        signal: dict = {}
        if added:
            signal["add_rules"] = {"slugs": added, "ts": now_iso()}
        if removed:
            signal["drop_rules"] = {"slugs": removed, "ts": now_iso(),
                                    "erase": bool(body.erase)}
        merge_control(run_dir, signal)
    return {"ok": True, "added": added, "removed": removed,
            "live": live, "erased": bool(removed and body.erase and live),
            "rules": held}
