"""Whether a run's recorded cost covers its whole tree, read off the usage stream's arithmetic.

MIGRATION(expires=2027-01-15): this whole module, and the `mixed_accounting` / `integrity` /
`understated` / `child_volume` / `trustworthy` keys `per_run` serves from it, exist only for the
usage rows that understate a run which spawned children (R3112). It is deleted once they have
aged out of every window `per_run` reads.

A parent's usage folds its children in and each child also writes a row of its own, so a parent
reporting LESS than its children add up to is understated, whatever release wrote it.
"""

from __future__ import annotations

from rsched.runs.usage_stream import reading

#: The shortfall below which a parent is not called understated: rounding, or a child whose
#: last leg landed after its parent's fold. A missing subtree is far above it.
UNDERSTATEMENT_SLACK = 0.02


def child_volumes(records: list[dict]) -> dict[str, float]:
    """The volume a run's child rows report, summed over its whole tree, by root run id.

    A child's id is `<parent>#sub<n>`, nested ones repeating the suffix, so the part before the
    FIRST separator is the root.
    """
    totals: dict[str, float] = {}
    for rec in records:
        root, sep, _ = str(rec.get("run_id") or "").partition("#sub")
        volume = reading(rec.get("volume"))
        if rec.get("depth") and sep and root and volume is not None:
            totals[root] = totals.get(root, 0.0) + volume
    return totals


def understated(volume: float | None, children: float) -> bool:
    """Whether a run reports less than its own children add up to. No children, or no volume
    recorded at all, is no evidence either way: False.
    """
    if volume is None or not children:
        return False
    return volume < children * (1.0 - UNDERSTATEMENT_SLACK)


def integrity(rows: list[dict]) -> dict:
    """How many of a routine's profiled runs are understated, counted and in words."""
    short = sum(1 for r in rows if r["understated"])
    return {
        "understated_runs": short,
        "checked_runs": len(rows),
        "with_children": sum(1 for r in rows if r["child_volume"]),
        "detail": (
            f"{short} of {len(rows)} runs report less volume than their own "
            f"child rows sum to (>{UNDERSTATEMENT_SLACK:.0%} short) — the accounting "
            "defect closed in 0.494.0 (R3112). Their cost is a floor, not a figure; a "
            "median spanning them and later runs measures the fix too."
        ) if short else (
            f"all {len(rows)} runs account for their own child rows; no figure here is "
            "understated by R3112."
        ),
    }
