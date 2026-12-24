"""The setup surface's CAPABILITY rows — the routine's capability mapping read against the
conduct docs it holds: a held doc whose `requires:` are not switched on, a capability no held
doc asks for, a reserved util the library does not have, and the one capability whose effect is
the routine itself.

Enforcement reads capabilities ONLY, so the doc layer can never widen what a run may do — which
also means a mapping that reached disk without the save-time floor is simply obeyed. These rows
are where that shows.
"""

from __future__ import annotations

from rsched.config import RoutineConfig
from rsched.permissions.capabilities import DEFAULT_KIND_SOURCE, split_util_verb

from .nodes import BLOCKS, NOTE, node


def held_utils(cfg: RoutineConfig) -> list[str]:
    """Every reserved-util entry this routine holds — bare names and `name:verb` — sorted."""
    return sorted(set((cfg.capabilities or {}).get("utils") or []))


def _util_held(held: set[str], entry: str) -> bool:
    """Does a routine holding `held` honour a doc reserving `entry`? A bare grant covers every
    verb; a verb grant under a doc reserving the whole util is a deliberate narrowing, which is
    still a grant and not a shortfall.
    """
    bare, verb = split_util_verb(entry)
    return (entry in held or bare in held
            or (not verb and any(split_util_verb(h)[0] == bare for h in held)))


def _covering_doc(cfg: RoutineConfig, lib_requires: dict, util: str) -> str:
    """The held conduct doc whose `requires:` names this util, or `""` — the first by slug, so
    a util two docs require names the same one on every read.
    """
    for slug in sorted(cfg.permissions or []):
        named = (lib_requires.get(slug) or {}).get("utils") or []
        if util in {split_util_verb(u)[0] for u in named}:
            return slug
    return ""


def absent_util_node(cfg: RoutineConfig, lib_requires: dict, name: str) -> dict:
    """A reserved util the library does not have, with the ONE act that settles it.

    Only a run writes a util, so the performable half is to stop holding it — and where that
    works depends on what holds it. While a held doc requires the util, a save raises the
    mapping to cover that doc and puts any drop straight back: the fix then names the doc and
    nothing else. Otherwise the name comes off the routine's own mapping.
    """
    effect = "no util by that name is in the library"
    doc = _covering_doc(cfg, lib_requires, name)
    if doc:
        return node(f"util:{name}", "absent", BLOCKS,
                    f"held as a reserved util, required by the conduct doc {doc!r}", effect,
                    {"kind": "install_util", "name": name, "doc": doc}, {"doc": doc})
    return node(f"util:{name}", "absent", BLOCKS, "held as a reserved util", effect,
                {"kind": "install_util", "name": name})


def self_revision_nodes(cfg: RoutineConfig) -> list[dict]:
    """A routine that may rewrite its OWN instructions says so. Never wrong — it is an
    improver's whole job — but it is the one capability whose effect is the routine itself.
    Nothing is unmet, so the row carries no fix.
    """
    if "write_recipe" not in ((cfg.capabilities or {}).get("actions") or []):
        return []
    return [node("action:write_recipe", "on", NOTE,
                 "this routine may rewrite its own instructions",
                 "main.md / stages/ / tuning.yaml are writable by its runs; "
                 "routine.yaml stays sealed", source={"doc": "recipe-authoring"})]


def unsatisfied_nodes(cfg: RoutineConfig, lib_requires: dict) -> list[dict]:
    """Held docs whose `requires:` the mapping does not cover — impossible through a save, so
    a hit means the file was edited by hand. `effect` says what it costs and `fix` hands over
    the exact switches.
    """
    caps = cfg.capabilities or {}
    held = set(held_utils(cfg))
    out: list[dict] = []
    for slug in cfg.permissions or []:
        req = lib_requires.get(slug) or {}
        missing = [a for a in req.get("actions") or [] if a not in (caps.get("actions") or [])]
        missing += [f"util:{u}" for u in req.get("utils") or [] if not _util_held(held, u)]
        if missing:
            out.append(node(f"permission:{slug}", "unsatisfied", BLOCKS,
                            "held, but its requires: are not switched on",
                            "enforcement reads capabilities only, so it fails closed: "
                            + ", ".join(missing),
                            {"kind": "switch_on", "entity": slug, "missing": missing},
                            {"doc": slug}))
    return out


def uncovered_nodes(cfg: RoutineConfig, lib_requires: dict) -> list[dict]:
    """The INVERSE misconfiguration: a capability no held doc asks for.

    Nothing is broken — the routine really can do the thing — but it can do it for a reason the
    permissions panel does not show. So it is reported with its two ways out: hold a doc that
    requires it, or drop it from the routine's mapping.
    """
    caps = cfg.capabilities or {}
    covering = {u for slug in cfg.permissions or []
                for u in (lib_requires.get(slug) or {}).get("utils") or []}
    covering_actions = {a for slug in cfg.permissions or []
                        for a in (lib_requires.get(slug) or {}).get("actions") or []}
    held_docs = set(cfg.permissions or [])
    covering_names = {split_util_verb(u)[0] for u in covering}
    out: list[dict] = []
    for util in caps.get("utils") or []:
        if util in covering or split_util_verb(util)[0] in covering_names:
            continue
        out.append(node(f"util:{util}", "uncovered", NOTE,
                        "switched on, but no held conduct doc requires it",
                        "the run may call it, with none of the conduct prose that "
                        "normally comes with it",
                        {"kind": "cover_or_drop", "entity": f"util:{util}"}))
    for action in caps.get("actions") or []:
        if action in covering_actions or DEFAULT_KIND_SOURCE.get(action) in held_docs:
            continue
        out.append(node(f"action:{action}", "uncovered", NOTE,
                        "switched on, but no held conduct doc requires it",
                        "the run may use it, with none of the conduct prose that "
                        "normally comes with it",
                        {"kind": "cover_or_drop", "entity": f"action:{action}"}))
    return out
