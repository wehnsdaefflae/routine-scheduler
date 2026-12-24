"""Two read models fold ONE usage stream into per-recipe-version medians — pinned to agree.
`engine/overhead.WINDOW`/`MIN_RUNS` and `measures/regression.REGRESSION_WINDOW`/`MIN_RUNS` are
the same two numbers, derived from the same measurement of the same stream, and they feed one
remedy: run_health's regression banner with its roll-back, and the `recipe:overhead` row with its
`revise_recipe`. Two windows over one stream pointed at one remedy is how a routine is told to
revise for one reason while the other reader sees nothing — so they are PINNED, the idiom
`engine/wrongturn.WARN_STREAK` already uses for `loop.REPEAT_WARN` ("a second copy of a constant
is how two readings of 'the run is stuck' drift apart"). Deliberately different is allowed;
silently different is not: a reader that needs its own number changes this pin and says why, in
the same change. The second pin is the disagreement that is REAL — the two readers attribute a
pre-stamp run to a recipe version differently, on purpose: run_health date-maps it and reports it
`inferred`, while overhead_reading compares `recipe_commit` for equality, so an unstamped row
joins the `None` bucket. Which one is right is an open decision, and this holds that both
behaviours stay DECLARED, so neither can change into the other without a test saying so.
"""

from __future__ import annotations

from pathlib import Path

from helpers import write_usage_stream
from rsched.core import memo
from rsched.engine import overhead
from rsched.library.recipe_versions import recipe_log
from rsched.measures import overhead_reading, regression, run_health
from run_builders import git_in


def test_the_two_readers_fold_the_same_stream_over_the_same_window():
    assert regression.REGRESSION_WINDOW == overhead.WINDOW, (
        "the regression heuristic and the overhead invariant read different numbers of runs "
        "off one stream — pin them, or change this test and say which reader needs its own")
    assert regression.MIN_RUNS == overhead.MIN_RUNS, (
        "the two readers disagree about how few runs judge nothing")


def test_the_overhead_column_and_the_invariant_admit_the_same_runs(tmp_path: Path):
    """One admission rule, not two: the per-version median on the development view and the fleet
    invariant both set a run under `MIN_ACTIONS` landed actions aside, through the one predicate.
    """
    home = tmp_path / "routines"
    d = home / "r"
    d.mkdir(parents=True)
    (d / "main.md").write_text("# v1\n", encoding="utf-8")
    for argv in (("init", "-q"), ("add", "-A"), ("commit", "-qm", "scaffold")):
        git_in(d, *argv, date="2026-07-01T10:00:00+00:00")
    commit = recipe_log(d)[0]["commit"]

    rows = []
    for i, (share, landed) in enumerate([(0.9, 4), (0.5, 40), (0.1, 40)], start=1):
        process = round(share * landed)
        rows.append({"routine": "r", "run_id": f"r:x{i}", "depth": 0, "status": "ok",
                     "turns": 10, "volume": 1_000, "recipe_commit": commit,
                     "ts": f"2026-07-0{i}T07:00:00+00:00",
                     "quality": {"overhead": {"task": landed - process, "process": process,
                                              "friction": 0, "by_rule": 0,
                                              "process_share": share}}})
    write_usage_stream(home, rows)
    memo.reset()

    admitted = [overhead_reading.measured_share(r) for r in rows]
    assert admitted == [None, 0.5, 0.1], (
        "the share a bucket median folds is not the share the invariant judges — the run too "
        "short to be evidence (4 landed actions, 90% process) must be set aside by both")
    r = overhead_reading.reading(home, "r", d)
    assert r is not None and r["too_short"] == 1
    assert [x["process_share"] for x in r["runs"]] == [0.5, 0.1]


def test_the_two_readers_attribute_a_pre_stamp_run_differently_and_say_so(tmp_path: Path):
    """The disagreement is declared, not discovered: an unstamped row is this version's run for
    run_health (date-mapped, counted `inferred`) and NO version's run for overhead_reading.
    """
    rec = {"routine": "r", "run_id": "r:old", "depth": 0, "status": "ok", "turns": 10,
           "volume": 1_000, "ts": "2026-07-05T07:00:00+00:00",
           "quality": {"overhead": {"task": 30, "process": 10, "friction": 0, "by_rule": 0,
                                    "process_share": 0.25}}}
    assert "recipe_commit" not in rec
    write_usage_stream(tmp_path / "routines", [rec])
    memo.reset()

    # overhead_reading: compared for EQUALITY against the routine's current recipe, so a row
    # carrying no stamp reads as `None` — the bucket of an unversioned dir, not of this version.
    assert rec.get("recipe_commit") is None
    assert overhead_reading.measured_share(rec) == 0.25, "the share itself is readable either way"
    # run_health: date-mapped onto the newest version not after the run, and REPORTED as inferred
    commit, inferred = run_health._assign(rec, [(run_health.instant("2026-07-01T10:00:00+00:00"),
                                                 "c1")])
    assert (commit, inferred) == ("c1", True), (
        "run_health stopped date-attributing pre-stamp runs — if that is deliberate, the "
        "`inferred` column and this pin change together")
