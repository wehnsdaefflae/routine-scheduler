"""How many RECIPE changes could be judged at all, week by week (D263, docs/run-analytics.md).

A recipe change is JUDGEABLE when both of its sides reached `MIN_RUNS` — the bar every verdict
in `change_effects` needs before it says anything but `too few runs`. A change still collecting
its after-side (verdict `measuring`) is PENDING and counted apart, never as a failure: it may yet
reach the bar. The week's `share` is judgeable over settled (judgeable + not), so a week whose
changes are all pending has no share. This is the measure routine-improver's evidence bar
(`change_effects.evaluable`) is meant to move; the fleet timeline's own `volume` series is the
other half of the target (no dearer per run).
"""

from __future__ import annotations

from collections import defaultdict

from .change_fleet import MIN_RUNS
from .change_timeline import week_label


def is_recipe(change: dict) -> bool:
    """Did this change move the recipe (alone or among other parts of the behaviour key)?"""
    return any(isinstance(w, dict) and w.get("kind") == "recipe" for w in change.get("what") or [])


def state(change: dict) -> str:
    """`judgeable`, `pending` (still collecting its after-side) or `unjudgeable`."""
    if int(change.get("runs_before") or 0) >= MIN_RUNS and \
            int(change.get("runs_after") or 0) >= MIN_RUNS:
        return "judgeable"
    return "pending" if change.get("verdict") == "measuring" else "unjudgeable"


def by_week(per_routine: dict[str, list[dict]]) -> dict[str, dict]:
    """`{week label: {changes, judgeable, pending, share}}` over every routine's recipe changes."""
    weeks: dict[str, dict] = defaultdict(lambda: {"changes": 0, "judgeable": 0, "pending": 0})
    for changes in per_routine.values():
        for change in changes:
            label = week_label(str(change.get("at") or ""))
            if label is None or not is_recipe(change):
                continue
            row, kind = weeks[label], state(change)
            row["changes"] += 1
            if kind != "unjudgeable":
                row[kind] += 1
    for row in weeks.values():
        settled = row["changes"] - row["pending"]
        row["share"] = round(row["judgeable"] / settled, 3) if settled else None
    return dict(weeks)


def annotate(timeline: list[dict], per_routine: dict[str, list[dict]]) -> list[dict]:
    """The fleet timeline with each week's `recipe` reading beside its signals (an empty week
    reads zero changes and no share).
    """
    weeks = by_week(per_routine)
    empty = {"changes": 0, "judgeable": 0, "pending": 0, "share": None}
    return [{**w, "recipe": weeks.get(w["week"], empty)} for w in timeline]
