"""The setup surface's ROW: what one typed need is, what an unmet one costs, and how two rows
about one entity merge. Every emitter speaks this vocabulary and none of them owns it; nothing
here reads a routine or a library.

A row's `fix` is its machine-readable REMEDY — a `kind` plus that kind's parameters, naming WHAT
has to happen and never where a reader does it. A row that is not unmet carries none: an offer
on a deliberate switch or a finished routine would be an offer to undo it.
"""

from __future__ import annotations

from pathlib import Path

#: What an unmet need COSTS, worst first — consequence, not severity in the abstract: "will this
#: break, or interrupt, or is it just worth knowing?"
BLOCKS = "blocks"           # the call is rejected or fails — the run cannot do the thing
INTERRUPTS = "interrupts"   # the run stops mid-way to ask, spending a turn and your attention
NOTE = "note"               # worth knowing; nothing is broken
OK = "ok"
SEVERITY_ORDER = {BLOCKS: 0, INTERRUPTS: 1, NOTE: 2, OK: 3}


def covered(path: Path, roots: list[Path]) -> bool:
    """Is `path` inside (or equal to) one of `roots`? The same containment the sandbox uses."""
    return any(path == root or root in path.parents for root in roots)


def node(eid: str, state: str, severity: str, why: str, effect: str = "",
         fix: dict | None = None, source: dict | None = None) -> dict:
    """One row: the entity, its state, what that costs, why it is needed and what it does.

    `source` is machine-readable PROVENANCE — the conduct doc, the utils, the lane, the gate
    check or the recipe that put the row here — so a reader groups rows by owner without
    parsing `why`. `fix` is the remedy; a kind is emitted by the call that names it and
    consumed in FOUR registrations (docs/rules-permissions.md, "Adding a `fix` kind"): its
    words (`remedies.REMEDIES`), its panel (the console's `FIX` map), its anchor and its
    browser journey. tests/policy/test_policy_setup_remedies.py reads the kinds off the
    emitters' source, so a call names its severity and its `fix` literally.

    UNMET decides who carries a fix, whatever the row costs; a row that is not unmet carries
    none, so an absent fix always means "nothing has to be done".
    """
    return {"id": eid, "state": state, "severity": severity, "why": why,
            "effect": effect, "fix": fix or {}, "source": source or {}}


def _rank(row: dict) -> tuple[int, int]:
    return SEVERITY_ORDER[row["severity"]], 1 if row.get("fix") else 0


def one_row_per_entity(rows: list[dict]) -> list[dict]:
    """One row per entity id, chosen by a STATED precedence rather than by the order the checks
    ran in: worst severity wins, and at equal severity the row with NO fix wins.

    Two checks legitimately reach one id — `action:write_recipe` is reported as the deliberate
    switch it is (no fix) and as uncovered by any held doc (with one). A fix-less row reports
    something that is not unmet, and the same entity being unmet on another reading never makes
    an offer to undo the deliberate half correct.
    """
    best: dict[str, dict] = {}
    for row in rows:
        prev = best.get(row["id"])
        if prev is None or _rank(row) < _rank(prev):
            best[row["id"]] = row
    return list(best.values())
