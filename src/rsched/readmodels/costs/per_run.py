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

#: How many of a routine's most recent runs `typical` reads. BOUNDED, like the trend's own
#: windows: an unbounded reading spans every release the routine has ever had, so one figure
#: answers for behaviour that has since changed — and it never leaves behind what an old
#: defect wrote. Wider than `REGRESSION_WINDOW` because `typical` answers "what does a run of
#: this cost", which a five-run median says too thinly.
TYPICAL_WINDOW = 10


def _run_row(rec: dict) -> dict:
    """One run of the profile: what it cost."""
    return {"run_id": str(rec.get("run_id") or ""), "ts": str(rec.get("ts") or ""),
            "status": str(rec.get("status") or ""),
            "turns": int(reading(rec.get("turns")) or 0),
            "volume": reading(rec.get("volume")),
            "notional_cost": reading(rec.get("notional_cost"))}


def _window(rows: list[dict]) -> dict:
    """What a run typically cost over `rows`, and how many of them that reading rests on."""
    volumes = [r["volume"] for r in rows if r["volume"] is not None]
    notionals = [r["notional_cost"] for r in rows if r["notional_cost"] is not None]
    return {"runs": len(rows),
            "measured": len(volumes),
            "volume_median": median(volumes),
            "volume_max": max(volumes, default=0.0),
            "notional_median": median(notionals),
            "notional_priced": len(notionals),
            "turns_median": median([float(r["turns"]) for r in rows])}


def cost_profile(routines_home: Path, slug: str, *, window: int = REGRESSION_WINDOW) -> dict:
    """What a run of `slug` costs: `typical` over its last `TYPICAL_WINDOW` runs, the last
    `window` runs (`recent`) against the `window` before them (`baseline`), and the `trend`
    verdict on that same pair.

    Every reading here is BOUNDED to recent runs, so none of them answers for a release the
    routine no longer runs — and `typical_runs` says how many the median rests on, because a
    routine with three runs and one with thirty give that figure different weight.
    """
    records = usage_runs(routines_home)
    mine = live_runs(routines_home, [rec for rec in records if not rec.get("depth")], slug)
    rows = [_run_row(rec) for rec in mine]

    recent_rows, baseline_rows = rows[-window:], rows[:-window][-window:]
    return {
        "slug": slug,
        "runs": len(rows),
        "typical": _window(rows[-TYPICAL_WINDOW:]),
        "typical_window": TYPICAL_WINDOW,
        "baseline": {**_window(baseline_rows), "runs_detail": baseline_rows},
        "recent": {**_window(recent_rows), "runs_detail": recent_rows},
        "trend": recent_trend(mine, window=window),
    }
