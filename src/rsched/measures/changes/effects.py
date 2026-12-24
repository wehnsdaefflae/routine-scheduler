"""Did a change help? — every change to a routine FOUND from its own runs and JUDGED by them.
Nothing declares a change: it is a boundary between consecutive runs whose behaviour key differs
(`keys.py`), and the runs either side of it (at most `WINDOW`, each side of ONE key) are compared
signal by signal (`signals.py`) into one verdict — `improved`, `regressed`, `mixed`, `no effect`,
`measuring` (the newest change, still filling) or `too few runs`.

Runs are grouped by INCARNATION, never bare slug: an archived slug created again names two
routines. Flag-first: nothing here reverts or proposes anything.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core import memo
from rsched.fleet.incarnations import (
    ARCHIVE,
    Incarnation,
    archived_dirs,
    incarnation_of,
    incarnations,
)
from rsched.measures.overhead_reading import current_recipe
from rsched.runs.usage_stream import stream_path, usage_runs

from . import moment
from .fleet import fleet, releases
from .keys import diff, engines, reconstructed, segments
from .signals import MIN_RUNS, WINDOW, baseline, judge, overall, run_signals
from .timeline import weekly, with_recipe_weeks


def incarnation_runs(routines_home: Path) -> dict[str, tuple[Incarnation, list[dict]]]:
    """Fingerprinted depth-0 runs per routine INCARNATION, keyed by its name — a live routine's
    slug, an archived one's dir name — oldest first, the order the stream wrote them in. A
    conversation or a background task belongs to no routine.
    """
    archived = archived_dirs(routines_home)
    incs: dict[str, list[Incarnation]] = {}
    out: dict[str, tuple[Incarnation, list[dict]]] = {}
    for rec in usage_runs(routines_home):
        slug = str(rec.get("routine") or "")
        if rec.get("depth") != 0 or not rec.get("fingerprint") or not slug:
            continue
        if slug not in incs:
            incs[slug] = incarnations(routines_home, slug, archived)
        inc = incarnation_of(incs[slug], str(rec.get("run_id") or "").rsplit(":", 1)[-1])
        if inc is not None:
            out.setdefault(inc.name, (inc, []))[1].append(rec)
    return out


def routine_runs(routines_home: Path) -> dict[str, list[dict]]:
    """The LIVE routines' runs — an archived routine's runs under the same slug are another
    routine's.
    """
    return {name: runs for name, (inc, runs) in incarnation_runs(routines_home).items()
            if inc.live}


def _evaluate(before: list[dict], after: list[dict], *, current: bool) -> dict:
    """One change's rate verdict over its two windows; `current` marks the newest change, whose
    short after-side is still filling rather than lost.
    """
    judged = judge([run_signals(r) for r in before], [run_signals(r) for r in after])
    if len(before) >= MIN_RUNS and len(after) >= MIN_RUNS:
        verdict = overall(judged["dimensions"])
    else:
        verdict = "measuring" if current and len(before) >= MIN_RUNS else "too few runs"
    return {"verdict": verdict, "runs_before": len(before), "runs_after": len(after),
            "reconstructed": reconstructed([*before, *after]), **judged}


def _changes_of(runs: list[dict], routine_dir: Path | None) -> list[dict]:
    """One routine's changes, newest first. `engines` names the releases that landed inside a
    change's windows — the confounder a reader must see — and `frictions` is its moment test.
    """
    segs = segments(runs)
    out = []
    for i in range(1, len(segs)):
        (old_key, old_runs), (new_key, new_runs) = segs[i - 1], segs[i]
        before, after = old_runs[-WINDOW:], new_runs[:WINDOW]
        what = diff(old_key, new_key)
        out.append({"at": str(new_runs[0].get("ts") or ""),
                    "run_id": str(new_runs[0].get("run_id") or ""),
                    "what": what,
                    "engines": engines([*before, *after]),
                    **_evaluate(before, after, current=i == len(segs) - 1),
                    "frictions": moment.judge(segs, i, what, routine_dir)})
    return out[::-1]


def changes(routines_home: Path) -> dict:
    """The whole read model: per-routine changes (newest first) of the LIVE routines, and the
    readings across the fleet — engine releases, the model and rule roll-up, the weekly
    timeline — over every incarnation, the archived ones (`archived`) included: a routine that
    is gone still ran on those releases. Memoized on the usage stream and on the two dirs whose
    entries say which routines exist.
    """
    path = stream_path(routines_home)

    def compute() -> dict:
        everything = incarnation_runs(routines_home)
        by_name = {name: runs for name, (_inc, runs) in everything.items()}
        bases = {name: baseline(runs) for name, runs in by_name.items()}
        per = {name: _changes_of(runs, routines_home / name if inc.live else None)
               for name, (inc, runs) in everything.items()}
        verdicts = {(name, ch["run_id"]): ch["verdict"] for name, chs in per.items()
                    for ch in chs}
        live = {name for name, (inc, _runs) in everything.items() if inc.live}
        return {"routines": {name: chs for name, chs in per.items() if name in live},
                "releases": releases(by_name, bases), "fleet": fleet(by_name, bases, verdicts),
                "timeline": with_recipe_weeks(weekly(by_name, bases), per),
                "archived": sorted(set(by_name) - live),
                "measured_runs": sum(len(r) for r in by_name.values())}

    return memo.memoized_shared(f"change-effects:{path}",
                                [path, routines_home, routines_home / ARCHIVE], compute)


def evaluable(routines_home: Path, slug: str) -> dict:
    """May this routine's recipe be edited AGAIN yet, or has its current version not been
    measured? — `{routine, recipe_commit, runs_on_recipe, min_runs, evaluable, newest_change}`.
    An editor that re-edits before the previous edit has `MIN_RUNS` runs destroys its own
    evidence.

    `runs_on_recipe` counts the measured runs whose `recipe_commit` is the one the routine's git
    history CURRENTLY names — not the newest change's `runs_after`: a change is a boundary in the
    whole behaviour key, so a model switch opens a new window while the recipe stands unedited.
    Both figures are returned, so a caller weighing an edit sees the confounder.

    `evaluable` is false when the current recipe cannot be identified (no git history): the
    conservative answer is the one that does not authorize an edit.
    """
    commit = current_recipe(routines_home / slug)
    runs = routine_runs(routines_home).get(slug, [])
    on_recipe = sum(1 for r in runs if (r.get("recipe_commit") or None) == commit) if commit else 0
    chs = changes(routines_home)["routines"].get(slug, [])
    newest = chs[0] if chs else None
    return {"routine": slug, "recipe_commit": commit, "runs_on_recipe": on_recipe,
            "min_runs": MIN_RUNS, "evaluable": bool(commit) and on_recipe >= MIN_RUNS,
            "newest_change": ({"at": newest["at"], "verdict": newest["verdict"],
                               "runs_after": newest["runs_after"],
                               "what": newest["what"]} if newest else None)}


def routine_timeline(routines_home: Path, slug: str) -> list[dict]:
    """One live routine's own weeks — the timeline's reading with the routine as its fleet."""
    runs = routine_runs(routines_home).get(slug, [])
    return weekly({slug: runs}, {slug: baseline(runs)}) if runs else []


def routine_summaries(routines_home: Path) -> list[dict]:
    """One row per routine that has a measured change — how many, and the newest one's verdict
    and time — newest change first.
    """
    per = changes(routines_home)["routines"]
    return sorted(({"routine": slug, "changes": len(chs), "latest": chs[0]["verdict"],
                    "at": chs[0]["at"]} for slug, chs in per.items() if chs),
                  key=lambda r: r["at"], reverse=True)
