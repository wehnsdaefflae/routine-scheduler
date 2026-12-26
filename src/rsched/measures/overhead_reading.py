"""Is this routine's run time going to its task? — the PROCESS-OVERHEAD invariant, per routine:
the MEDIAN `process_share` of its newest measured runs UNDER ITS CURRENT RECIPE, judged against
the fleet bar. The remedy the reading names is a recipe revision, so a recipe change resets the
window — except that `MIN_RUNS` consecutive runs over the bar are over whatever the recipe did.

The usage stream is the ONE source: a run whose row carries no `overhead` is unmeasured and left
out, never recomputed from a transcript and never read as zero. A gate-skipped fire writes no
row, so it is no run here. The fold is memoized SHARED — anything reading it keeps it read-only.
"""

from __future__ import annotations

import statistics
from pathlib import Path

from rsched.core import memo
from rsched.library.recipe_versions import recipe_log
from rsched.runs.usage_stream import stream_path, usage_runs

#: The buckets a run's landed actions are counted into, and the keys its `overhead` record
#: carries them under. `BY_RULE` is an action the run took by rule — the finish, the outcome
#: script, a recipe-ordered stage read: counted in the share's denominator, never charged to it,
#: because no recipe revision can remove it.
TASK, PROCESS, FRICTION, BY_RULE = "task", "process", "friction", "by_rule"

#: The fleet bar: a routine whose median `process_share` reaches this is dominated by its own
#: process. It is CALIBRATED against a hand classification of the fleet's runs (the table is in
#: docs/run-analytics.md) — never move it without re-running the calibration.
THRESHOLD = 0.27
#: Newest measured runs read, and how many to judge at all — one long run is no habit. PINNED to
#: the regression heuristic's window and floor (tests/measures/test_overhead_readers_agree.py).
WINDOW = 5
MIN_RUNS = 3
#: How many LANDED ACTIONS a run needs before its share is evidence. A short run's unavoidable
#: process actions alone put it over the bar, so it is set aside rather than judged; the number
#: is conservative on purpose — lowering it would start judging runs nothing has calibrated.
MIN_ACTIONS = 12


def _share(rec: dict) -> float | None:
    q = rec.get("quality")
    o = q.get("overhead") if isinstance(q, dict) else None
    share = o.get("process_share") if isinstance(o, dict) else None
    return float(share) if isinstance(share, (int, float)) and not isinstance(share, bool) \
        else None


def _landed(rec: dict) -> int | None:
    """The run's landed-action total — its bucket counts summed, the denominator its share was
    taken over — or None when it carries none. None is UNKNOWN, never zero: a row written before
    the counts existed must not read as a run that landed nothing.
    """
    q = rec.get("quality")
    o = q.get("overhead") if isinstance(q, dict) else None
    if not isinstance(o, dict):
        return None
    counts = [o.get(k) for k in (TASK, PROCESS, FRICTION, BY_RULE)]
    if not any(isinstance(c, int) and not isinstance(c, bool) for c in counts):
        return None
    return sum(c for c in counts if isinstance(c, int) and not isinstance(c, bool))


def _too_short(landed: int | None) -> bool:
    """A run too SHORT to be evidence (`MIN_ACTIONS`) — set aside, not counted as healthy. An
    unknown total stays in.
    """
    return landed is not None and int(landed) < MIN_ACTIONS


def measured_share(rec: dict) -> float | None:
    """One usage record's admitted `process_share`, or None when it is no reading here — an
    unmeasured row, or a run too short to be evidence. The ONE admission rule: a second reader
    of this stream with its own is how two readings of one routine's overhead come to disagree.
    """
    share = _share(rec)
    return None if share is None or _too_short(_landed(rec)) else share


def _measured(routines_home: Path) -> dict[str, list[dict]]:
    """`{routine: [run, …]}` — every measured depth-0 run, oldest first, with its recipe."""
    out: dict[str, list[dict]] = {}
    for rec in usage_runs(routines_home):
        if rec.get("depth") != 0 or (share := _share(rec)) is None:
            continue
        out.setdefault(str(rec.get("routine") or ""), []).append(
            {"run_id": str(rec.get("run_id") or ""), "process_share": share,
             "recipe_commit": rec.get("recipe_commit") or None,
             "landed": _landed(rec)})
    return out


def current_recipe(routine_dir: Path) -> str | None:
    """The routine's current recipe version — the newest commit touching its recipe files — or
    None for a dir without git history. READ-ONLY, unlike
    `recipe_versions.current_recipe_commit`, which snapshots dirty recipe files at a run's
    start: a read model never commits.
    """
    git = Path(routine_dir) / ".git"
    if not git.is_dir():
        return None

    def newest() -> str | None:
        log = recipe_log(Path(routine_dir), limit=1)
        return str(log[0]["commit"]) if log else None

    return memo.memoized(f"overhead-recipe:{routine_dir}", [git / "HEAD", git / "logs" / "HEAD"],
                         newest)


def reading(routines_home: Path, slug: str, routine_dir: Path | None = None) -> dict | None:
    """One routine's reading over its runs of the CURRENT recipe — `median`, the `runs` it was
    taken over (oldest first), `recipe_commit`, `threshold`, `judged` (enough runs under this
    recipe to say anything), `min_actions` and `too_short` (runs of this recipe set aside as too
    short to be evidence), `persistent`, `across_recipes` and `over` — or None when no run of
    this recipe was measured, or every one of them was too short to judge. `routine_dir`
    defaults to `<routines_home>/<slug>`; an unversioned dir compares as `None` to `None`.

    `persistent` is the exception to the recipe window: the newest `MIN_RUNS` measured runs of
    ANY recipe are all over the bar, at least one of them under the current recipe. Without it
    a routine revised more often than every third run is never judged; a real cut breaks the
    streak with its first run under the bar, and a recipe nothing has run yet is not judged on
    its predecessor's runs.
    """
    home = Path(routines_home)
    path = stream_path(home)
    measured = memo.memoized_shared(f"overhead-measured:{path}", [path],
                                    lambda: _measured(home))
    commit = current_recipe(routine_dir or home / slug)
    of_recipe = [r for r in measured.get(slug, []) if r["recipe_commit"] == commit]

    def short(r: dict) -> bool:
        return _too_short(r.get("landed"))

    too_short = sum(1 for r in of_recipe if short(r))
    runs = [r for r in of_recipe if not short(r)][-WINDOW:]
    latest = [r for r in measured.get(slug, []) if not short(r)][-MIN_RUNS:]
    persistent = len(latest) >= MIN_RUNS and any(
        r["recipe_commit"] == commit for r in latest) and all(
        r["process_share"] >= THRESHOLD for r in latest)
    across = persistent and len(runs) < MIN_RUNS
    if across:
        runs = latest
    if not runs:
        return None
    median = round(statistics.median(r["process_share"] for r in runs), 3)
    judged = len(runs) >= MIN_RUNS
    return {"routine": slug, "median": median, "recipe_commit": commit,
            "runs": [{"run_id": r["run_id"], "process_share": r["process_share"]} for r in runs],
            "threshold": THRESHOLD, "judged": judged,
            "min_actions": MIN_ACTIONS, "too_short": too_short,
            "persistent": persistent, "across_recipes": across,
            "over": (judged and median >= THRESHOLD) or persistent}


def describe(r: dict) -> str:
    """The reading in one clause — the words the surface row, the alarm and `validate` share.
    It says MEASURED so nobody counts a routine's gate-skipped fires against the share.
    """
    if r.get("across_recipes"):
        return (f"each of its last {len(r['runs'])} runs spent at least "
                f"{round(100 * r['threshold'])}% of its actions on its own process and harness "
                f"friction (median {round(100 * r['median'])}%), across recipe changes that did "
                "not bring it under the bar")
    return (f"the median of its last {len(r['runs'])} MEASURED runs under its current recipe "
            f"spent {round(100 * r['median'])}% of their actions on its own process and harness "
            f"friction (the fleet bar is {round(100 * r['threshold'])}%)")
