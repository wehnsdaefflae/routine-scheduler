"""What ONE RUN of a routine costs — the figure a budget is set in — and what the cost trend flag
compared when it fired.

A READER ONLY: the quantities are `usage_stream.spend`'s, the runs its fold, and the verdict is
`regression.recent_trend` reported verbatim over the same pair of windows, so this profile and
the routine page can never disagree about whether a routine is flagged. An unmeasured or
malformed value is no reading, never a zero.
"""

from __future__ import annotations

from pathlib import Path

from rsched.fleet.incarnations import live_runs
from rsched.measures.regression import REGRESSION_WINDOW, median, recent_trend
from rsched.runs.usage_stream import reading, usage_runs

from . import accounting


def _run_row(rec: dict, children: dict[str, float]) -> dict:
    """One run of the profile: what it cost, and whether that figure covers its tree."""
    run_id = str(rec.get("run_id") or "")
    volume = reading(rec.get("volume"))
    child_volume = children.get(run_id, 0.0)
    return {"run_id": run_id, "ts": str(rec.get("ts") or ""),
            "status": str(rec.get("status") or ""),
            "turns": int(reading(rec.get("turns")) or 0),
            "volume": volume, "notional_cost": reading(rec.get("notional_cost")),
            "child_volume": child_volume,
            "understated": accounting.understated(volume, child_volume)}


def _window(rows: list[dict]) -> dict:
    """What a run typically cost over `rows`, and how many of them that reading rests on."""
    volumes = [r["volume"] for r in rows if r["volume"] is not None]
    notionals = [r["notional_cost"] for r in rows if r["notional_cost"] is not None]
    understated = sum(1 for r in rows if r["understated"])
    return {"runs": len(rows),
            "measured": len(volumes),
            "volume_median": median(volumes),
            "volume_max": max(volumes, default=0.0),
            "notional_median": median(notionals),
            "notional_priced": len(notionals),
            "turns_median": median([float(r["turns"]) for r in rows]),
            "understated_runs": understated,
            "trustworthy": not understated}


def cost_profile(routines_home: Path, slug: str, *, window: int = REGRESSION_WINDOW) -> dict:
    """What a run of `slug` costs: `typical` over EVERY run it has, the last `window` runs
    (`recent`) against the `window` before them (`baseline`), and the `trend` verdict on that
    same pair.

    `mixed_accounting` names the sides holding understated runs. A consumer reads it before it
    renders the two medians: across that boundary they are two different quantities.
    """
    records = usage_runs(routines_home)
    mine = live_runs(routines_home, [rec for rec in records if not rec.get("depth")], slug)
    children = accounting.child_volumes(records)
    rows = [_run_row(rec, children) for rec in mine]

    recent_rows, baseline_rows = rows[-window:], rows[:-window][-window:]
    recent, baseline = _window(recent_rows), _window(baseline_rows)
    return {
        "slug": slug,
        "runs": len(rows),
        "typical": _window(rows),
        "baseline": {**baseline, "runs_detail": baseline_rows},
        "recent": {**recent, "runs_detail": recent_rows},
        "trend": recent_trend(mine, window=window),
        "mixed_accounting": [name for name, side in (("recent", recent), ("baseline", baseline))
                             if side["understated_runs"]],
        "integrity": accounting.integrity(rows),
    }
