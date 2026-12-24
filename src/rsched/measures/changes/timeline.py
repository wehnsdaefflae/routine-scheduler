"""The fleet WEEK by week — how the system as a whole ran while releases kept landing, on the
same per-run signals a single change is judged on (`signals.py`), plus how many of the week's
RECIPE changes could be judged at all.

Every routine counts ONCE per week, whatever its run count. A cost signal is read against the
routine's own median, so `1.2` is "a fifth dearer than usual" for a small routine and a large one
alike, and the fleet's value is the median of those; a rate or a count is read as it is and the
fleet's value is the mean. Weeks without a run are kept, empty, so the sequence has no holes.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from statistics import mean, median

from .keys import engine, version_key
from .signals import MIN_RUNS, SIGNALS, aggregate, normalized, run_signals


def _monday(ts: object) -> date | None:
    """The Monday of the week a stamp falls in; None when the stamp is unreadable."""
    try:
        day = datetime.fromisoformat(str(ts or "")).date()
    except ValueError:
        return None
    return day - timedelta(days=day.weekday())


def _label(monday: date) -> str:
    year, week, _day = monday.isocalendar()
    return f"{year}-W{week:02d}"


def _fleet_value(per_routine: list[float], how: str) -> float | None:
    if not per_routine:
        return None
    return round(median(per_routine) if how == "median" else mean(per_routine), 3)


def weekly(by_routine: dict[str, list[dict]], bases: dict[str, dict]) -> list[dict]:
    """`[{week, start, runs, routines, rebuilt, without_quality, releases, models, signals}]`,
    oldest first — `signals` maps every signal to the fleet's value that week (None: no
    reading). `bases` is each routine's own `signals.baseline`.

    `releases` are those first run that week, `models` the main models its runs ran on, and
    `rebuilt` / `without_quality` count the runs that are a gap rather than a reading.
    """
    weeks: dict[date, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    first_run: dict[str, date] = {}
    for name, runs in by_routine.items():
        for rec in runs:
            monday = _monday(rec.get("ts"))
            if monday is None:
                continue
            weeks[monday][name].append(rec)
            release = engine(rec)
            if release and (release not in first_run or monday < first_run[release]):
                first_run[release] = monday
    if not weeks:
        return []
    out = []
    monday, last = min(weeks), max(weeks)
    while monday <= last:
        out.append(_one_week(monday, weeks.get(monday, {}), bases, first_run))
        monday += timedelta(days=7)
    return out


def _one_week(monday: date, routines: dict[str, list[dict]], bases: dict[str, dict],
              first_run: dict[str, date]) -> dict:
    runs = [r for recs in routines.values() for r in recs]
    values = {name: [normalized(run_signals(r), bases[name]) for r in recs]
              for name, recs in routines.items()}
    signals = {sig.name: _fleet_value([v for vals in values.values()
                                       if (v := aggregate(vals, sig)) is not None], sig.how)
               for sig in SIGNALS}
    models = Counter(str(fp.get("model_id")) for r in runs
                     if (fp := r.get("fingerprint") or {}).get("model_id")
                     and "model_id" not in (fp.get("unknown") or ()))
    return {"week": _label(monday), "start": monday.isoformat(), "runs": len(runs),
            "routines": len(routines),
            "rebuilt": sum(1 for r in runs
                           if (r.get("fingerprint") or {}).get("source") == "reconstructed"),
            "without_quality": sum(1 for r in runs if not r.get("quality")),
            "releases": sorted((v for v, w in first_run.items() if w == monday), key=version_key),
            "models": dict(models.most_common()), "signals": signals}


def _is_recipe(change: dict) -> bool:
    """Did this change move the recipe (alone or among other parts of the behaviour key)?"""
    return any(isinstance(w, dict) and w.get("kind") == "recipe" for w in change.get("what") or [])


def _judgeability(change: dict) -> str:
    """`judgeable` (both sides reached `MIN_RUNS`), `pending` (still collecting its after-side,
    so it may yet reach the bar) or `unjudgeable`.
    """
    if int(change.get("runs_before") or 0) >= MIN_RUNS and \
            int(change.get("runs_after") or 0) >= MIN_RUNS:
        return "judgeable"
    return "pending" if change.get("verdict") == "measuring" else "unjudgeable"


def recipe_weeks(per_routine: dict[str, list[dict]]) -> dict[str, dict]:
    """`{week label: {changes, judgeable, pending, share}}` over every routine's recipe changes.

    `share` is judgeable over SETTLED (judgeable + not): a pending change is counted apart,
    never as a failure, so a week whose changes are all pending has no share.
    """
    weeks: dict[str, dict] = defaultdict(lambda: {"changes": 0, "judgeable": 0, "pending": 0})
    for changes in per_routine.values():
        for change in changes:
            monday = _monday(change.get("at"))
            if monday is None or not _is_recipe(change):
                continue
            row, kind = weeks[_label(monday)], _judgeability(change)
            row["changes"] += 1
            if kind != "unjudgeable":
                row[kind] += 1
    for row in weeks.values():
        settled = row["changes"] - row["pending"]
        row["share"] = round(row["judgeable"] / settled, 3) if settled else None
    return dict(weeks)


def with_recipe_weeks(timeline: list[dict], per_routine: dict[str, list[dict]]) -> list[dict]:
    """The fleet timeline with each week's `recipe` reading beside its signals (an empty week
    reads zero changes and no share).
    """
    weeks = recipe_weeks(per_routine)
    empty = {"changes": 0, "judgeable": 0, "pending": 0, "share": None}
    return [{**w, "recipe": weeks.get(w["week"], empty)} for w in timeline]
