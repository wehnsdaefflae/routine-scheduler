"""The `library-drift` Decisions cards: one per gap where a routine holds something the library no
longer satisfies, queued when a library change opens it and withdrawn once it closes.

Cards and the operator's settled answers are both matched on the gap itself (`library/drift`), not
on the commit that arrived, so an answered gap is not asked about again until it changes. A gap
also closes without the library moving: a secret stored, a settings accept, a routine archived.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import NamedTuple

from rsched.config import ServerConfig, load_routine
from rsched.library import drift
from rsched.messages import pending
from rsched.setup.surface import routine_surface

from . import library_git

log = logging.getLogger("rsched.library_watch")

KIND = "library-drift"


class Gaps(NamedTuple):
    """Every blocking gap in the fleet, `<slug>:<node id>` → (slug, node), and the slugs that
    resolved: a routine that did not load or resolve says nothing about its cards.
    """

    blocking: dict[str, tuple[str, dict]]
    resolved: set[str]


def resolve(server: ServerConfig) -> Gaps:
    """Read every routine's setup surface against the library as it stands. Only what BLOCKS
    counts, since an interrupt already asks at the moment it matters — and never a gap the
    routine's own recipe owns, which is not the library's doing.
    """
    blocking: dict[str, tuple[str, dict]] = {}
    resolved: set[str] = set()
    home = server.routines_home
    for d in sorted(p for p in home.iterdir() if p.is_dir() and not p.name.startswith(".")):
        cfg, _ = load_routine(d)
        if cfg is None:
            continue
        try:
            surface = routine_surface(server, cfg)
        except (OSError, ValueError):
            continue
        resolved.add(cfg.slug)
        for node in surface["nodes"]:
            if node["severity"] == "blocks" and "recipe" not in node.get("source", {}):
                blocking[f"{cfg.slug}:{node['id']}"] = (cfg.slug, node)
    return Gaps(blocking, resolved)


def reconcile(server: ServerConfig, head: str, prev: str) -> None:
    """After the library moved from `prev` to `head`: withdraw what closed, then queue a card for
    each gap that has neither an open card nor a settled answer.
    """
    home = server.routines_home
    gaps = resolve(server)
    # Read before the withdrawal, which retires the answer to a gap that merely widened — the one
    # place the re-ask can still be explained from. The skip below reads the store after it, so an
    # answer retired with its gap cannot silence that gap opening again.
    answered = drift.load(home)
    _withdraw_closed(home, gaps)
    skip = {drift.of_record(rec) for rec in _cards(home)} | set(drift.load(home))
    for entity, (slug, node) in gaps.blocking.items():
        gap = drift.fingerprint(slug, node)
        if gap in skip:
            continue
        trigger = drift.trigger(head, node, library_git.commits_touching(
            server.libraries_home, prev, head, drift.source_paths(node)))
        reask = drift.reask_reason(answered, slug, node)
        fields = {"entity": entity, "gap": gap, "node": node, "head": head, "trigger": trigger,
                  **({"reask": reask} if reask else {})}
        # The queue folds on the entity, so a gap that widens under an open card keeps that card.
        pending.queue(server, kind=KIND, routine=slug, run_id="", fields=fields,
                      summary=f"{slug}: {node['id']} — {node['why']}. {trigger}"
                              + (f" {reask}" if reask else ""))
        log.info("library drift: %s — %s", entity, trigger)


def sweep(server: ServerConfig) -> None:
    """Withdraw what closed while the library stood still. Resolving reads every routine, so it is
    skipped when there is neither a card nor a settled answer it could retire.
    """
    home = server.routines_home
    if _cards(home) or drift.load(home):
        _withdraw_closed(home, resolve(server))


def _cards(home: Path) -> list[dict]:
    return [rec for rec in pending.load_all(home) if rec.get("kind") == KIND]


def _withdraw_closed(home: Path, gaps: Gaps) -> None:
    """Drop every card, and every settled answer, whose gap is closed or whose routine is gone;
    a routine that did not resolve keeps its own.
    """
    for rec in _cards(home):
        entity = str((rec.get("fields") or {}).get("entity") or "")
        if _closed(home, gaps, str(rec.get("routine") or ""), still_open=entity in gaps.blocking):
            pending.drop(home, str(rec["id"]))
            log.info("library drift closed: %s", entity)
    live = {drift.fingerprint(slug, node) for slug, node in gaps.blocking.values()}
    stale = [key for key, answer in drift.load(home).items()
             if _closed(home, gaps, str(answer.get("routine") or ""), still_open=key in live)]
    for key in drift.forget(home, stale):
        log.info("library drift settlement retired, its gap is closed: %s", key)


def _closed(home: Path, gaps: Gaps, slug: str, *, still_open: bool) -> bool:
    if not (home / slug / "routine.yaml").is_file():
        return True
    return slug in gaps.resolved and not still_open
