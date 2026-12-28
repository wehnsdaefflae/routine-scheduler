"""A routine's OUTCOME against its COST, run by run — the evidence an outcome review starts from.
Each run of a routine that declares an outcome records what its `scripts/outcome.py` measured
beside what the run cost; this reads that back as one series and says, over a window of weeks,
what moved and what it cost to move it.

It reads nothing the routine says about itself — no status, no Done-when verdict. A run whose
outcome could not be measured is shown as such (`error`), never as a zero, and a measure with
fewer than two readings in the window has no change, not a change of 0.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from rsched.config import RoutineConfig
from rsched.fleet.incarnations import live_runs
from rsched.runs.usage_stream import usage_runs

#: The review window when none is asked for: four weeks is two dozen runs of a daily routine,
#: and a routine that moved nothing in a month at its cost has told you what it will do next.
DEFAULT_WEEKS = 4


#: How many of the newest runs the review carries as its `series`.
_SERIES_TAIL = 60


def _when(ts: object) -> datetime | None:
    """`ts` as an instant; a stamp without an offset is read as UTC."""
    try:
        when = datetime.fromisoformat(str(ts))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def series(routines_home: Path, slug: str) -> list[dict]:
    """Every depth-0 run of the routine, oldest first: its outcome reading and its cost."""
    runs = live_runs(routines_home,
                     [r for r in usage_runs(routines_home) if not r.get("depth")], slug)
    out = []
    for r in runs:
        raw = r.get("outcome_measures")
        measured: dict = raw if isinstance(raw, dict) else {}
        out.append({"ts": r.get("ts"), "run_id": r.get("run_id"), "status": r.get("status"),
                    "turns": r.get("turns"), "volume": r.get("volume"),
                    "notional_cost": r.get("notional_cost"),
                    "values": measured.get("values") or {},
                    "absent": measured.get("absent") or [], "error": measured.get("error")})
    return out


def _measure_change(rows: list[dict], measure: dict) -> dict:
    """One declared measure over the window: its first and last reading, their difference, and
    how many runs could not compute it at all (`absent`).

    An absent reading is this measure's alone: the run that could not compute a median over a
    day with no send still measured everything else it declares, and those readings are in the
    series. `absent` is what says a thin series is thin because the measure was unmeasurable,
    not because the routine did not run.
    """
    readings = [(row["ts"], row["values"][measure["id"]]) for row in rows
                if measure["id"] in row["values"]]
    out: dict = {**measure, "readings": len(readings),
                 "absent": sum(1 for row in rows if measure["id"] in (row.get("absent") or [])),
                 "first": None, "last": None, "change": None}
    if readings:
        out["first"], out["last"] = readings[0][1], readings[-1][1]
    if len(readings) >= 2:
        out["change"] = round(readings[-1][1] - readings[0][1], 6)
    return out


def review(routines_home: Path, cfg: RoutineConfig, *, weeks: int = DEFAULT_WEEKS,
           now: datetime | None = None) -> dict:
    """The routine's outcome and cost over the last `weeks`; `declared: false` when it declares
    no outcome contract.

    Per measure: a `count` (a running total) moved by `change = last - first`, a `level` went
    from `first` to `last`, and `better` says which direction is progress. `per_unit` is the
    window's volume per unit of a count's progress — None when it made none, the reading a
    review exists to surface. `cost` sums the window's runs, their volume and their notional
    dollars where measured (`notional_runs` says how many carried one).
    """
    contract = cfg.outcome
    rows = series(routines_home, cfg.slug)
    since = (now or datetime.now(UTC)) - timedelta(weeks=weeks)
    window = [r for r in rows if (w := _when(r["ts"])) is not None and w >= since]
    volume = sum(int(r["volume"]) for r in window if r["volume"] is not None)
    priced = [r["notional_cost"] for r in window if r["notional_cost"] is not None]
    measures = [_measure_change(window, m.model_dump()) for m in contract.measures] \
        if contract else []
    for m in measures:
        progress = m["change"] if m["better"] == "higher" else \
            (-m["change"] if m["change"] is not None else None)
        m["per_unit"] = (round(volume / progress) if m["kind"] == "count" and progress
                         and progress > 0 else None)
    return {"slug": cfg.slug, "declared": contract is not None,
            "principal": contract.principal if contract else "", "weeks": weeks,
            "measures": measures,
            "cost": {"runs": len(window), "volume": volume,
                     "unmeasured_runs": sum(1 for r in window if r["volume"] is None),
                     "notional": round(sum(priced), 2), "notional_runs": len(priced)},
            "unreadable_runs": sum(1 for r in window if r["error"]),
            "series": rows[-_SERIES_TAIL:]}
