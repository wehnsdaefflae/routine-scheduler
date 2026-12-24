"""Did a change help? — every change to a routine FOUND from its own runs and JUDGED by them.

Nothing declares a change. Every depth-0 run's usage record carries a fingerprint
(engine/finish/runrecord.py) and the recipe commit; a CHANGE is a boundary between consecutive runs
of a routine whose BEHAVIOUR KEY differs (measures/change_keys.py) — the recipe, the
behaviour-relevant config, the main model, its effort, the deliberation level, a held rule's text.
The runs just before it and the runs just after it (at most `WINDOW` each, each side only runs of
ONE key) are compared signal by signal (measures/change_signals.py) on correctness, completeness and
effectiveness, and the change gets one verdict:

- `improved` / `regressed` — some dimension moved one way and none the other;
- `mixed` — both ways (cheaper but less complete, say): a person weighs it;
- `no effect` — nothing moved past its noise threshold;
- `measuring` — the newest change, its after-window still filling;
- `too few runs` — another change came before either side reached `MIN_RUNS`. That is a finding
  too: a routine whose recipe changes every run cannot be told to have improved.

What reached many routines at once — an ENGINE RELEASE (never part of a routine's key: several
land a day), a rule's revision, a model switch — is judged across the fleet as well, its holders'
windows POOLED (measures/change_fleet.py), and the weekly timeline (change_timeline.py) reads
the fleet over a stretch of releases. A release that lands inside a routine change's windows is
named beside it (`engines`) — the confounder a reader must see.

The history reaches back past the record: runs from before fingerprints existed were REBUILT
from git (the one-shot run-record backfill, honoured 2026-11-12). What could not be recovered
is UNKNOWN, and an unknown
component is a wildcard — it never makes a change, and a change's `what` names only components
known on both sides; a verdict drawn on rebuilt runs carries `reconstructed`. A slug that was
archived and created again names two routines, so runs are grouped by INCARNATION
(fleet/incarnations.py): the per-routine changes are the live routines', the fleet readings
take the archived ones too.

Beside the rate verdict every change carries the MOMENT TEST (measures/change_frictions.py):
whether the failures that repeated before it — by the signatures every run records
(measures/frictions.py) — came back after it. It needs two runs a side instead of three of one
key, names every neighbouring change its window had to reach across (`confounded`), and judges
what a recipe commit says it `Addresses:` on its own line.

Flag-first, like the recipe-health regression flag: nothing here reverts or proposes anything.
The config-optimizer reads it to propose a pending change; a person reads it on the Changes page.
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
from rsched.runs.usage_stream import stream_path, usage_runs

from . import change_evaluability, change_frictions
from .change_fleet import MIN_RUNS, WINDOW, fleet, releases
from .change_keys import diff, engines, reconstructed, segments
from .change_signals import baseline, judge, overall, run_signals
from .change_timeline import weekly
from .overhead_reading import current_recipe as recipe_of


def incarnation_runs(routines_home: Path) -> dict[str, tuple[Incarnation, list[dict]]]:
    """Fingerprinted depth-0 runs per routine INCARNATION (fleet/incarnations.py), keyed by
    its name — a live routine's slug, an archived one's dir name — oldest first, the order the
    stream wrote them in. A conversation or a background task belongs to no routine.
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
    judged = judge([run_signals(r) for r in before], [run_signals(r) for r in after])
    if len(before) >= MIN_RUNS and len(after) >= MIN_RUNS:
        verdict = overall(judged["dimensions"])
    else:
        verdict = "measuring" if current and len(before) >= MIN_RUNS else "too few runs"
    return {"verdict": verdict, "runs_before": len(before), "runs_after": len(after),
            "reconstructed": reconstructed([*before, *after]), **judged}


def _changes_of(runs: list[dict], routine_dir: Path | None) -> list[dict]:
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
                    # the moment test: did the failures it met come back?
                    "frictions": change_frictions.judge(segs, i, what, routine_dir)})
    return out[::-1]                                           # newest first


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
                "timeline": change_evaluability.annotate(weekly(by_name, bases), per),
                "archived": sorted(set(by_name) - live),
                "measured_runs": sum(len(r) for r in by_name.values())}

    return memo.memoized_shared(f"change-effects:{path}",
                                [path, routines_home, routines_home / ARCHIVE], compute)


def evaluable(routines_home: Path, slug: str) -> dict:
    """May this routine's recipe be edited AGAIN yet, or has its current version not been
    measured? — `{routine, recipe_commit, runs_on_recipe, min_runs, evaluable, newest_change}`.

    The defect it answers: the median recipe version gets two runs, and only 14% of recipe
    changes had `MIN_RUNS` on both sides, so most changes can never be judged at all — the read
    model calls them `too few runs`. An editor that re-edits before the previous edit has runs
    destroys its own evidence, and no reader could tell it so.

    `runs_on_recipe` counts this routine's measured depth-0 runs whose `recipe_commit` is the
    one the routine's git history CURRENTLY names — not the newest change's `runs_after`, which
    is the right figure for judging that change and the wrong one here: a change is a boundary
    in the whole BEHAVIOUR KEY (measures/change_keys.py), so a model switch or a rule revision
    opens a new window while the recipe stands unedited, and reading `runs_after` would report a
    freshly measured recipe as unmeasured. Both figures are returned — `newest_change` carries
    the change reading — because a caller weighing whether to edit wants to see the confounder
    rather than have one number chosen for it.

    `evaluable` is false when the current recipe cannot be identified (a routine dir with no git
    history yields no commit): an editor that cannot tell which version it is looking at has no
    evidence either way, and the conservative answer is the one that does not authorize an edit.
    Flag-first, like everything else here: nothing refuses an edit, and this proposes nothing.
    """
    commit = recipe_of(routines_home / slug)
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


def summary(routines_home: Path) -> list[dict]:
    """One line per routine that has a measured change: how many, the newest verdict."""
    per = changes(routines_home)["routines"]
    return sorted(({"routine": slug, "changes": len(chs), "latest": chs[0]["verdict"],
                    "at": chs[0]["at"]} for slug, chs in per.items() if chs),
                  key=lambda r: r["at"], reverse=True)
