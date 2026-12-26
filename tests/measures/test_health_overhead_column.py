"""The PROCESS-OVERHEAD median in a routine's per-recipe-version health payload (R4095).
Every run has recorded how its actions split between task and process since the invariant
shipped, and no console surface read the measure: of its four readers, three are read by a model
and the fourth is a verdict row, while "did my recipe revision buy its improvement?" is a trend —
a column beside the medians the version table already carries.
"""

from __future__ import annotations

from helpers import write_usage_stream
from rsched.config import ServerConfig
from rsched.core import memo
from rsched.measures import overhead_reading
from rsched.measures.run_health import routine_health
from run_builders import git_in


def _setup(tmp_path):
    server = ServerConfig()
    server.routines_home = tmp_path / "routines"
    d = server.routines_home / "gitr"
    d.mkdir(parents=True)
    (d / "main.md").write_text("# v1\n", encoding="utf-8")
    git_in(d, "init", "-q", date="2026-07-01T10:00:00+00:00")
    git_in(d, "add", "-A", date="2026-07-01T10:00:00+00:00")
    git_in(d, "commit", "-qm", "scaffold", date="2026-07-01T10:00:00+00:00")
    return server, d


def _leg(run: str, day: int, share: float, landed: int = 40) -> dict:
    process = round(share * landed)
    return {"routine": "gitr", "run_id": f"gitr:{run}", "depth": 0, "status": "ok",
            "turns": 10, "volume": 1_000_000, "ts": f"2026-07-{day:02d}T07:00:00+00:00",
            "quality": {"overhead": {"task": landed - process, "process": process,
                                     "friction": 0, "by_rule": 0, "process_share": share}}}


def _bucket(server, d):
    return next(b for b in routine_health(server, d, "gitr")["versions"] if b["runs"])


def test_each_version_bucket_carries_the_process_overhead_median(tmp_path):
    """The bucket reports the MEDIAN share of its own runs and the count it was taken over, and
    the payload serves the fleet bar — so the view renders a figure against a reference.
    """
    server, d = _setup(tmp_path)
    write_usage_stream(server.routines_home,
                       [_leg("a", 1, 0.1), _leg("b", 2, 0.5), _leg("c", 3, 0.3)])
    memo.reset()

    h = routine_health(server, d, "gitr")
    bucket = next(b for b in h["versions"] if b["runs"])
    assert bucket["overhead_median"] == 0.3, "the median of 0.1/0.5/0.3 is 0.3"
    assert bucket["overhead_runs"] == 3
    assert h["overhead_threshold"] == overhead_reading.THRESHOLD, (
        "the bar is SERVED with the payload, so no view carries a second copy of it")


def test_an_unmeasured_version_has_no_reading_rather_than_a_zero(tmp_path):
    """0 is the BEST possible share, so a bucket with nothing to report must say nothing: a
    version whose runs were never measured would otherwise render as the healthiest one.
    """
    server, d = _setup(tmp_path)
    write_usage_stream(server.routines_home, [
        {"routine": "gitr", "run_id": "gitr:u", "depth": 0, "status": "ok",
         "turns": 10, "volume": 1_000_000, "ts": "2026-07-01T07:00:00+00:00"}])
    memo.reset()

    bucket = _bucket(server, d)
    assert bucket["runs"] == 1
    assert bucket["overhead_median"] is None and bucket["overhead_runs"] == 0


def test_a_run_too_short_to_judge_is_not_in_the_versions_median(tmp_path):
    """The column folds the share through the INVARIANT's own admission, so a four-action run
    whose share is structurally high cannot drag a version's figure over the bar.
    """
    server, d = _setup(tmp_path)
    write_usage_stream(server.routines_home,
                       [_leg("s", 1, 0.9, landed=4), _leg("a", 2, 0.1), _leg("b", 3, 0.1)])
    memo.reset()

    bucket = _bucket(server, d)
    assert bucket["runs"] == 3, "every run is still a run of this version"
    assert bucket["overhead_runs"] == 2 and bucket["overhead_median"] == 0.1, (
        "the short run entered the median — the column applied an admission of its own")


def test_the_median_is_not_recomputed_from_the_counts(tmp_path):
    """ONE SOURCE per value: the share is the figure the run RECORDED, never re-derived here
    from the buckets beside it — a recomputation is a second answer to one question.
    """
    server, d = _setup(tmp_path)
    rec = _leg("a", 1, 0.5)
    rec["quality"]["overhead"]["process_share"] = 0.42        # the recorded figure disagrees
    write_usage_stream(server.routines_home, [rec])
    memo.reset()

    assert _bucket(server, d)["overhead_median"] == 0.42
