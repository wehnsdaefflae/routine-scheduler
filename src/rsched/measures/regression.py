"""Is a routine clearly WORSE than it was? — one deterministic heuristic, asked two ways: of the
runs either side of a recipe change (`regression_flag`), and of the last runs against the ones
before them whatever recipe produced either (`recent_trend`), because a library rule revision
reaches every holder at once and moves no recipe commit.

Plain thresholds over window medians and rate deltas, pure over usage records, and it FLAGS only:
reverting stays a person's click. Legs are folded into runs before anything is counted, and an
unmeasured or malformed value is no reading — never a zero, which would drag a median.
"""

from __future__ import annotations

import statistics

from rsched.runs.usage_stream import fold_legs, reading

#: Runs on each side of a comparison — about a week of a daily routine; a wider window buys no
#: quiet. PINNED equal to the overhead invariant's window
#: (tests/measures/test_overhead_readers_agree.py): both fold one stream towards one remedy, and two
#: silently different windows is how one reader asks for a revision the other cannot see.
REGRESSION_WINDOW = 5
#: Below this many runs a side nothing is judged: at two, ONE failure clears `FAIL_RATE_JUMP`.
MIN_RUNS = 3
#: The rise in fail rate that flags. A five-run fail rate moves in steps of 0.2, and one step is
#: inside the ordinary variation between unchanged windows.
FAIL_RATE_JUMP = 0.4
#: Turn and volume medians must grow by this ratio AND by an absolute floor to flag: the ratio
#: alone would flag a 2→3-turn routine, the floor alone would miss a small routine tripling. The
#: ratio sits at the 95th percentile of variation between unchanged adjacent windows, so lowering
#: it re-enters that band (tests/measures/test_regression.py). These constants are MEASUREMENTS:
#: re-measure with the scheduler-builder routine's `scripts/regression_constants` before moving
#: one.
BALLOON_RATIO = 2.7
TURNS_FLOOR = 5
#: VOLUME is the whole context the model processed, cache reads included. Its floor is the median
#: absolute change between unchanged windows — and the WHOLE decision where the before side has
#: no volume reading, since growth from nothing satisfies any ratio.
VOLUME_FLOOR = 2_000_000


def median(values: list[float]) -> float:
    """The median the flag and every per-version figure beside it are read by; 0.0 of nothing."""
    return float(statistics.median(values)) if values else 0.0


def readings(recs: list[dict], field: str) -> list[float]:
    """The usable values of one usage-record field. An unmeasured OR malformed row is no reading:
    a single-leg row reaches a reader exactly as it was written, and a 0 in its place would be a
    reading that can fire a flag by itself.
    """
    return [v for v in (reading(rec.get(field)) for rec in recs) if v is not None]


def _profile(recs: list[dict]) -> dict:
    ok = sum(1 for r in recs if r.get("status") == "ok")
    return {"runs": len(recs),
            "fail_rate": round(1 - ok / len(recs), 3) if recs else None,
            "turns_median": median([reading(r.get("turns")) or 0 for r in recs]),
            "volume_median": median(readings(recs, "volume"))}


def regression_flag(before: list[dict], after: list[dict], *,
                    window: int = REGRESSION_WINDOW) -> dict:
    """Are the (at most `window`) runs after a boundary clearly worse than those before it?

    `{evaluated, flagged, reasons, before, after}` — `reasons` name the numbers, so the flag is
    auditable, and `evaluated` is false while either side has fewer than `MIN_RUNS` runs.
    """
    before, after = fold_legs(before)[-window:], fold_legs(after)[:window]
    b, a = _profile(before), _profile(after)
    if len(before) < MIN_RUNS or len(after) < MIN_RUNS:
        return {"evaluated": False, "flagged": False, "reasons": [], "before": b, "after": a}
    reasons = []
    if (a["fail_rate"] or 0) - (b["fail_rate"] or 0) >= FAIL_RATE_JUMP:
        reasons.append(f"fail rate jumped {b['fail_rate']:.0%} → {a['fail_rate']:.0%} "
                       f"(threshold: +{FAIL_RATE_JUMP:.0%})")
    if (a["turns_median"] >= BALLOON_RATIO * b["turns_median"]
            and a["turns_median"] - b["turns_median"] >= TURNS_FLOOR):
        reasons.append(f"median turns ballooned {b['turns_median']:g} → "
                       f"{a['turns_median']:g} (≥{BALLOON_RATIO}× and +{TURNS_FLOOR})")
    if (a["volume_median"] >= BALLOON_RATIO * b["volume_median"]
            and a["volume_median"] - b["volume_median"] >= VOLUME_FLOOR):
        reasons.append(f"median volume ballooned {b['volume_median']:,.0f} → "
                       f"{a['volume_median']:,.0f} (≥{BALLOON_RATIO}× and "
                       f"+{VOLUME_FLOOR:,})")
    return {"evaluated": True, "flagged": bool(reasons), "reasons": reasons,
            "before": b, "after": a}


def recent_trend(records: list[dict], *, window: int = REGRESSION_WINDOW) -> dict:
    """The same heuristic keyed on TIME: the last `window` runs against the `window` before them,
    whatever recipe produced either side. Same thresholds as `regression_flag` deliberately, so
    a reader comparing the two reads a difference in WHAT changed, never in how it was judged.

    The legs are folded BEFORE the tail is sliced, because `window` is a count of RUNS: slicing
    first would let a run that finished in several legs eat its own window.
    """
    folded = fold_legs(records)
    return {**regression_flag(folded[:-window], folded[-window:], window=window),
            "window": window}
