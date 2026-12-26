"""Two readings fold one usage stream towards one remedy, a recipe revision: the regression flag of a
routine's versions and the fleet's process-overhead reading. They read the same number of runs and
set the same runs aside; where they differ, on a run without a recipe stamp, both sides are held."""

from __future__ import annotations

from pathlib import Path

from helpers import tmp_server, write_usage_stream
from rsched.core import memo
from rsched.measures import overhead_reading, regression
from rsched.measures.run_health import routine_health
from usage_rows import commit_recipe


def _run(i: int, share: float, landed: int = 40, **stamp: str) -> dict:
    process = round(share * landed)
    return {"routine": "r", "run_id": f"r:x{i}", "depth": 0, "status": "ok", "turns": 10,
            "volume": 1_000, "ts": f"2026-07-0{i}T17:00:00+00:00", **stamp,
            "quality": {"overhead": {"task": landed - process, "process": process, "friction": 0,
                                     "by_rule": 0, "process_share": share}}}


def _both(tmp_path: Path, stamped: bool, shares: list[tuple[float, int]]) -> tuple[dict, dict | None]:
    """The version's bucket and the fleet reading of one routine over the same rows."""
    server = tmp_server(tmp_path)
    home = server.routines_home
    commit = commit_recipe(home / "r", "# v1\n", date="2026-07-01T10:00:00+00:00")
    stamp = {"recipe_commit": commit} if stamped else {}
    write_usage_stream(home, [_run(i, share, landed, **stamp)
                              for i, (share, landed) in enumerate(shares, start=1)])
    memo.reset()
    (bucket,) = routine_health(server, home / "r", "r")["versions"]
    return bucket, overhead_reading.reading(home, "r")


def test_both_read_the_same_number_of_runs_and_judge_nothing_below_the_same_floor():
    """Two windows over one stream is how one reader asks for a revision the other cannot see."""
    assert regression.REGRESSION_WINDOW == overhead_reading.WINDOW
    assert regression.MIN_RUNS == overhead_reading.MIN_RUNS


def test_both_set_the_same_runs_aside(tmp_path):
    """A run of four landed actions is evidence for neither, whatever its share."""
    bucket, fleet = _both(tmp_path, True, [(0.9, 4), (0.5, 40), (0.1, 40)])
    assert (bucket["overhead_runs"], bucket["overhead_median"]) == (2, 0.3)
    assert fleet is not None and (fleet["too_short"], fleet["median"]) == (1, 0.3)


def test_a_run_without_a_recipe_stamp_is_dated_onto_a_version_by_one_and_left_out_by_the_other(
        tmp_path):
    """A declared difference: the version table dates the run and marks it inferred, the fleet
    reading compares stamps and does not count it."""
    bucket, fleet = _both(tmp_path, False, [(0.25, 40)] * 3)
    assert (bucket["runs"], bucket["inferred_runs"], bucket["overhead_median"]) == (3, 3, 0.25)
    assert fleet is None
