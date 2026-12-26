"""The SETUP SURFACE — one join answering "what does this routine still need?": its config
(permissions, rules, the capability mapping, grants, roots, machines, connections) against the
library's declarations (`requires:`, `expects:`, the headers of every reserved util it holds,
walked over `calls:`), the live stores and the routine's own files and runs. Each emitter module
returns rows; this one decides what to ask and counts the verdict.

NOTHING IS STORED: the library moves under every holder, so the surface is recomputed at each
read — which is what lets one function answer the routine page, `rsched validate` and run boot.
"""

from __future__ import annotations

from pathlib import Path

from rsched.config import RoutineConfig, ServerConfig
from rsched.library import reads
from rsched.permissions import declarations
from rsched.permissions.capabilities import split_util_verb
from rsched.secrets import store as secret_store
from rsched.utils import calltree

from . import capabilities, needs, routine
from .nodes import BLOCKS, INTERRUPTS, NOTE, SEVERITY_ORDER, one_row_per_entity

#: What the BOOT note carries: the gaps a RUN would otherwise discover the hard way. A NOTE is
#: addressed to the operator — the run can neither act on it nor be saved a turn by it — so it
#: stays on the routine page and in `rsched validate`.
BOOT_SEVERITIES = (BLOCKS, INTERRUPTS)


def _expects(cfg: RoutineConfig, permissions_home: Path, rules_home: Path) -> dict[str, dict]:
    """The soft edge of every held doc AND bound rule (a rule may expect, never require)."""
    perm_expects = declarations.library_expects(permissions_home)
    rule_expects = declarations.library_expects(rules_home)
    out = {slug: perm_expects[slug] for slug in cfg.permissions or [] if slug in perm_expects}
    out.update({slug: rule_expects[slug] for slug in cfg.rules or [] if slug in rule_expects})
    return out


def _util_rows(cfg: RoutineConfig, libraries_home: Path, lib_requires: dict) -> list[dict]:
    """What the reserved utils this routine holds need: each one's call tree's secrets and
    private stores, or — for a name the library does not have — the row that says so.
    """
    known = {u["name"] for u in reads.utils(libraries_home)}
    rows: list[dict] = []
    secret_needs: dict[str, list[str]] = {}
    fs_needs: list[tuple[str, str, str, str]] = []
    for name in sorted({split_util_verb(u)[0] for u in capabilities.held_utils(cfg)}):
        if name not in known:
            rows.append(capabilities.absent_util_node(cfg, lib_requires, name))
            continue
        tree = calltree.util_needs(libraries_home, name)
        for secret in sorted(tree.secrets - tree.optional):
            secret_needs.setdefault(secret, []).append(name)
        fs_needs += [(mode, path, f"the {name} util declares it as a private store", name)
                     for mode, path in tree.fs_paths]
    rows += needs.secret_nodes(cfg, secret_needs, set(secret_store.load_secrets()))
    rows += needs.fs_nodes(cfg, fs_needs)
    return rows


def routine_surface(server: ServerConfig, cfg: RoutineConfig, *,
                    libraries_home: Path | None = None) -> dict:
    """The full setup surface for one routine: `{nodes, verdict}`.

    `nodes` are rows (`nodes.node`), one per entity, worst first; `verdict` counts them —
    `ready` means nothing blocks and nothing interrupts. `libraries_home` reads the routine
    against ANOTHER library than the server's: how a proposed library change is judged before
    it is written (`library_impact`).
    """
    if libraries_home is None:
        libraries_home = server.libraries_home
        permissions_home, rules_home = server.permissions_home, server.rules_home
    else:
        permissions_home, rules_home = libraries_home / "permissions", libraries_home / "rules"
    lib_requires = declarations.library_requires(permissions_home)

    rows = needs.expects_nodes(cfg, _expects(cfg, permissions_home, rules_home),
                               getattr(server, "machines", {}) or {})
    rows += routine.schedule_nodes(server, cfg)
    rows += routine.phase_nodes(server, cfg)
    rows += routine.outcome_nodes(server, cfg)
    rows += routine.overhead_nodes(server, cfg)
    rows += routine.gate_nodes(server, cfg)
    rows += routine.script_nodes(cfg)
    rows += _util_rows(cfg, libraries_home, lib_requires)
    rows += capabilities.self_revision_nodes(cfg)
    rows += capabilities.unsatisfied_nodes(cfg, lib_requires)
    rows += capabilities.uncovered_nodes(cfg, lib_requires)
    rows = one_row_per_entity(rows)

    counts = {BLOCKS: 0, INTERRUPTS: 0, NOTE: 0}
    for row in rows:
        if row["severity"] in counts:
            counts[row["severity"]] += 1
    rows.sort(key=lambda row: (SEVERITY_ORDER[row["severity"]], row["id"]))
    return {"nodes": rows,
            "verdict": {"ready": counts[BLOCKS] == 0 and counts[INTERRUPTS] == 0,
                        "blocks": counts[BLOCKS], "interrupts": counts[INTERRUPTS],
                        "notes": counts[NOTE]}}
