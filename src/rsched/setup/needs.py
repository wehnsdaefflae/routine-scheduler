"""The setup surface's DECLARED NEEDS — what the docs, rules and util headers a routine holds
say it must have, checked against what it has. One join per kind of declaration: a util header's
`secrets:` (hard — the call fails without them), a util header's `fs:` private store (hard too:
a declaration narrows, it never asks), and a doc's or rule's `expects:` (the SOFT edge — prose
that presumes a binding).
"""

from __future__ import annotations

import os
from pathlib import Path

from rsched.config import RoutineConfig
from rsched.endpoints.routine_env import llm_env_vars
from rsched.machines.bindings import machine_env_vars

from .nodes import BLOCKS, INTERRUPTS, NOTE, OK, covered, node

#: Names the ENGINE supplies to a run beside the machine and endpoint variables — never the
#: secrets store's to hold.
_ENGINE_NAMES = frozenset({"RSCHED_ROUTINE", "RSCHED_API_TOKEN"})


def secret_nodes(cfg: RoutineConfig, needed: dict[str, list[str]],
                 store_keys: set[str]) -> list[dict]:
    """One row per secret a held util's call tree requires (`needed`: name → the utils that
    declare it). Absent from the store BLOCKS; undecided INTERRUPTS (one blocking access request
    at the first call); granted is OK; declined forever is a settled NOTE with no fix — a
    decline protects the credential, not the util, and the run is told at the call it makes.

    Names the engine supplies are skipped — the machine variables, the endpoint variables, the
    run's own identity and a connection's `<PROVIDER>_ACCESS_TOKEN`: no operator can add them
    to the store, and their real dependency is the binding, which `expects_nodes` covers.
    """
    out = []
    engine_injected = machine_env_vars() | llm_env_vars() | _ENGINE_NAMES
    grants = cfg.grants or {}
    for name in sorted(needed):
        if name in engine_injected or name.endswith("_ACCESS_TOKEN"):
            continue
        eid = f"secret:{name}"
        why = "needed by " + ", ".join(sorted(needed[name]))
        src = {"utils": sorted(needed[name])}
        decided = grants.get(eid)
        if name not in store_keys:
            out.append(node(eid, "absent", BLOCKS, why,
                            "not in the secrets store — the call runs without it",
                            {"kind": "add_secret", "name": name}, src))
        elif decided is False:
            out.append(node(eid, "denied", NOTE, why,
                            "you declined it forever — the run no longer asks; calls run "
                            "WITHOUT it (F756), so one that truly needs it fails inside the "
                            "util, which that call is told", source=src))
        elif decided is True:
            out.append(node(eid, "exposed", OK, why, source=src))
        else:
            out.append(node(eid, "undecided", INTERRUPTS, why,
                            "the first call declaring it stops the run to ask you",
                            {"kind": "grant", "entity": eid}, src))
    return out


def fs_nodes(cfg: RoutineConfig, needed: list[tuple[str, str, str, str]]) -> list[dict]:
    """One row per private store a held util declares (`needed`: mode, path, why, util). A
    store is reachable only when a granted root covers it — the declaration narrows, it never
    asks — so an uncovered one blocks rather than prompts.

    `$VAR` resolves as the sandbox resolves it (the daemon's environment, never the run's); a
    path naming an UNSET variable names nothing and is skipped, since a util may declare both a
    variable and its literal default.
    """
    out = []
    write_roots = [Path(p) for p in cfg.fs_write_roots or []]
    read_roots = [Path(p) for p in cfg.fs_read_roots or []]
    seen: set[str] = set()
    for mode, declared, why, util in needed:
        raw = os.path.expandvars(declared)
        if "$" in raw or raw in seen:
            continue
        seen.add(raw)
        path = Path(raw).expanduser()
        # the declaration says rw/ro, a root is granted as read or write: the fix speaks the
        # granting side, which is what the operator has to do
        axis = "write" if mode == "rw" else "read"
        eid = f"fs-{axis}:{raw}"
        ok = (covered(path, write_roots) if mode == "rw"
              else covered(path, write_roots + read_roots))
        src = {"utils": [util]}
        if ok:
            out.append(node(eid, "granted", OK, why, source=src))
        else:
            out.append(node(eid, "missing", BLOCKS, why,
                            "no granted root covers it — the util cannot reach it",
                            {"kind": "add_root", "mode": axis, "path": raw}, src))
    return out


def expects_nodes(cfg: RoutineConfig, expects: dict[str, dict],
                  machine_catalog: dict) -> list[dict]:
    """The SOFT edge: entities a doc's or a rule's prose presumes. `"*"` means "at least one of
    this class" — the prose explaining which one lives in the doc body, never in the key.
    """
    out: list[dict] = []
    write_roots = [Path(p) for p in cfg.fs_write_roots or []]
    read_roots = [Path(p) for p in cfg.fs_read_roots or []]
    for slug, mapping in sorted(expects.items()):
        for cls, names in sorted(mapping.items()):
            for name in names:
                eid = f"{cls}:{name}"
                why = f"{slug} expects it"
                src = {"doc": slug}
                if cls == "machine":
                    bound = list(cfg.machines or [])
                    if name == "*":
                        ok, detail = bool(bound), "no machine is bound to this routine"
                    else:
                        ok, detail = name in bound, f"machine {name!r} is not bound"
                    if not ok and not machine_catalog:
                        detail += " (and the machine catalog is empty)"
                    out.append(node(eid, "bound" if ok else "missing", OK if ok else INTERRUPTS,
                                    why, "" if ok else detail + " — every call returns nothing",
                                    {} if ok else {"kind": "bind_machine", "name": name}, src))
                elif cls in ("fs-write", "fs-read"):
                    roots = write_roots if cls == "fs-write" else write_roots + read_roots
                    ok = bool(roots) if name == "*" else covered(Path(name), roots)
                    # `"*"` asks for a root, not for THAT root, so the fix names no path
                    axis = "write" if cls == "fs-write" else "read"
                    out.append(node(eid, "granted" if ok else "missing",
                                    OK if ok else INTERRUPTS, why,
                                    "" if ok else "the routine has no root the prose can use",
                                    {} if ok else {"kind": "add_root", "mode": axis,
                                                   "path": "" if name == "*" else name}, src))
                elif cls == "connection":
                    ok = bool(cfg.connections) if name == "*" else name in (cfg.connections or {})
                    out.append(node(eid, "bound" if ok else "missing",
                                    OK if ok else INTERRUPTS, why,
                                    "" if ok else "no account is bound for it",
                                    {} if ok else {"kind": "bind_connection", "provider": name},
                                    src))
                # a `secret:` expectation is the util-header join's, which is the authority
    return out
