"""A routine's health by recipe version: which runs belong to which version of its recipe, whether
the newest change made them worse, what the last runs did whatever recipe ran them, and how its
partial runs ended. Read from the usage stream and the routine's git history."""

from __future__ import annotations

from health_rows import write_health
from held_clock import ago, hold_clock
from helpers import tmp_server, write_usage_stream
from rsched.core import memo
from rsched.health import stream
from rsched.measures import overhead_reading
from rsched.measures.run_health import routine_health
from usage_rows import commit_recipe


def _setup(tmp_path):
    """A server and one routine whose recipe has a single version."""
    server = tmp_server(tmp_path)
    d = server.routines_home / "gitr"
    return server, d, commit_recipe(d, "# v1\n", date="2026-07-01T10:00:00+00:00")


def test_a_run_belongs_to_the_version_it_was_stamped_with_or_the_one_in_force(tmp_path):
    """A stamped run is exact; a run without a stamp is dated onto the version in force and marked
    as inferred. The newest change is judged against the runs before it."""
    server, d, v1 = _setup(tmp_path)
    v2 = commit_recipe(d, "# v2\n", date="2026-07-10T10:00:00+00:00")

    records = [  # 3 unstamped ok runs under v1 (date-mapped), then 3 stamped failures on v2
        {"routine": "gitr", "run_id": f"gitr:2026070{i}-070000", "depth": 0, "status": "ok",
         "turns": 8, "volume": 400_000, "ts": f"2026-07-0{i}T07:10:00+00:00"}
        for i in (2, 3, 4)
    ] + [
        {"routine": "gitr", "run_id": f"gitr:2026071{i}-070000", "depth": 0,
         "status": "failed", "turns": 9, "volume": 410_000, "recipe_commit": v2,
         "asks_deferred": 2, "ts": f"2026-07-1{i}T07:10:00+00:00"}
        for i in (1, 2, 3)
    ] + [
        # depth>0 and other-routine records must not leak into the buckets
        {"routine": "gitr", "run_id": "gitr:x#sub1", "depth": 1, "status": "ok",
         "turns": 2, "volume": 10_000, "ts": "2026-07-13T08:00:00+00:00"},
        {"routine": "other", "run_id": "other:x", "depth": 0, "status": "ok",
         "turns": 2, "volume": 10_000, "ts": "2026-07-13T08:00:00+00:00"},
    ]
    write_usage_stream(server.routines_home, records)

    h = routine_health(server, d, "gitr")
    assert h["tracked"] is True
    by_commit = {b["commit"]: b for b in h["versions"]}
    assert by_commit[v1]["runs"] == 3
    assert by_commit[v1]["inferred_runs"] == 3           # date-mapped, honestly marked
    assert by_commit[v1]["ok"] == 3 and by_commit[v1]["fail_rate"] == 0
    assert by_commit[v2]["runs"] == 3
    assert by_commit[v2]["inferred_runs"] == 0           # engine-stamped, exact
    assert by_commit[v2]["failed"] == 3 and by_commit[v2]["fail_rate"] == 1
    assert by_commit[v2]["asks_deferred"] == 6
    assert by_commit[v2]["current"] and not by_commit[v1]["current"]
    assert by_commit[v1]["volume_runs"] == by_commit[v2]["volume_runs"] == 3

    reg = h["regression"]
    assert reg["evaluated"] and reg["flagged"] and reg["commit"] == v2
    assert any("fail rate" in r for r in reg["reasons"])


def test_a_volume_median_says_how_many_runs_it_was_read_off(tmp_path):
    """Runs without a volume reading leave the median at 0, which only the count beside it tells
    from a version whose runs cost nothing."""
    server, d, _v1 = _setup(tmp_path)
    write_usage_stream(server.routines_home, [
        {"routine": "gitr", "run_id": f"gitr:2026070{i}-070000", "depth": 0, "status": "ok",
         "turns": 8, "volume": None, "ts": f"2026-07-0{i}T07:10:00+00:00"} for i in (2, 3)])
    (bucket,) = routine_health(server, d, "gitr")["versions"]
    assert (bucket["runs"], bucket["volume_runs"], bucket["volume_median"]) == (2, 0, 0.0)


def test_the_current_version_is_shown_before_it_has_run(tmp_path):
    """A change nothing has run yet is unproven, which is worth showing."""
    server, d, _v1 = _setup(tmp_path)
    write_usage_stream(server.routines_home, [
        {"routine": "gitr", "run_id": "gitr:a", "depth": 0, "status": "ok",
         "turns": 5, "volume": 10_000, "ts": "2026-07-05T07:00:00+00:00"}])
    commit_recipe(d, "# v2\n", date="2026-07-10T10:00:00+00:00")
    h = routine_health(server, d, "gitr")
    current = next(b for b in h["versions"] if b["current"])
    assert current["runs"] == 0
    assert not h["regression"]["evaluated"]


def test_a_dir_without_history_keeps_its_runs_apart(tmp_path):
    """No version to file them under, so they are counted untracked and nothing is judged."""
    server = tmp_server(tmp_path)
    d = server.routines_home / "conv"
    d.mkdir(parents=True)
    write_usage_stream(server.routines_home, [
        {"routine": "conv", "run_id": "conv:a", "depth": 0, "status": "ok",
         "turns": 3, "volume": 5_000, "ts": "2026-07-05T07:00:00+00:00"}])
    h = routine_health(server, d, "conv")
    assert h["tracked"] is False and h["versions"] == []
    assert h["untracked"]["runs"] == 1
    assert not h["regression"]["flagged"]


def test_an_instance_without_a_usage_stream_has_an_empty_version(tmp_path):
    """A missing stream is no runs, not an error."""
    server, d, _v1 = _setup(tmp_path)
    h = routine_health(server, d, "gitr")
    assert [b["runs"] for b in h["versions"]] == [0]
    assert h["untracked"] is None


def test_a_cost_jump_without_a_recipe_change_is_in_the_trend(tmp_path, monkeypatch):
    """With one version there is nothing for the regression to compare; the trend sees the jump, and
    the endings say a budget forced the partial finish the usage stream cannot tell from a chosen
    one."""
    hold_clock(monkeypatch, stream)
    server, d, _v1 = _setup(tmp_path)
    cheap = [{"routine": "gitr", "run_id": f"gitr:c{i}", "depth": 0, "status": "ok",
              "turns": 5, "volume": 1_000_000, "ts": f"2026-07-0{i}T07:00:00+00:00"}
             for i in range(1, 6)]
    dear = [{"routine": "gitr", "run_id": f"gitr:d{i}", "depth": 0, "status": "partial",
             "turns": 5, "volume": 20_000_000, "ts": f"2026-07-1{i}T07:00:00+00:00"}
            for i in range(1, 6)]
    write_usage_stream(server.routines_home, cheap + dear)
    write_health(server.routines_home, [{"event": "budget_exhausted", "routine": "gitr",
                                         "run_id": "gitr:d1", "ts": ago(1),
                                         "detail": "turns 5/5"}])

    h = routine_health(server, d, "gitr")
    assert not h["regression"]["flagged"]             # one recipe version: nothing to compare
    assert h["trend"]["evaluated"] and h["trend"]["flagged"]
    assert any("volume ballooned" in r for r in h["trend"]["reasons"])
    assert h["endings"]["budget_exhausted"] == 1 and h["endings"]["run_partial"] == 0


def _leg(run: str, day: int, share: float, landed: int = 40) -> dict:
    process = round(share * landed)
    return {"routine": "gitr", "run_id": f"gitr:{run}", "depth": 0, "status": "ok",
            "turns": 10, "volume": 1_000_000, "ts": f"2026-07-{day:02d}T07:00:00+00:00",
            "quality": {"overhead": {"task": landed - process, "process": process,
                                     "friction": 0, "by_rule": 0, "process_share": share}}}


def _bucket(server, d):
    return next(b for b in routine_health(server, d, "gitr")["versions"] if b["runs"])


def test_a_version_carries_the_median_process_share_of_its_runs(tmp_path):
    """The median, how many runs it was taken over, and the fleet bar beside it, so no view keeps a
    second copy."""
    server, d, _v1 = _setup(tmp_path)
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
    """Zero is the best possible share, so a version whose runs were never measured would render as
    the healthiest one."""
    server, d, _v1 = _setup(tmp_path)
    write_usage_stream(server.routines_home, [
        {"routine": "gitr", "run_id": "gitr:u", "depth": 0, "status": "ok",
         "turns": 10, "volume": 1_000_000, "ts": "2026-07-01T07:00:00+00:00"}])
    memo.reset()

    bucket = _bucket(server, d)
    assert bucket["runs"] == 1
    assert bucket["overhead_median"] is None and bucket["overhead_runs"] == 0


def test_a_run_too_short_to_judge_is_not_in_the_versions_median(tmp_path):
    """The column admits the runs the fleet reading admits: a four-action run cannot drag a version
    over the bar."""
    server, d, _v1 = _setup(tmp_path)
    write_usage_stream(server.routines_home,
                       [_leg("s", 1, 0.9, landed=4), _leg("a", 2, 0.1), _leg("b", 3, 0.1)])
    memo.reset()

    bucket = _bucket(server, d)
    assert bucket["runs"] == 3, "every run is still a run of this version"
    assert bucket["overhead_runs"] == 2 and bucket["overhead_median"] == 0.1, (
        "the short run entered the median — the column applied an admission of its own")


def test_the_median_is_not_recomputed_from_the_counts(tmp_path):
    """The share is the figure the run recorded; a recomputation is a second answer to one question.
    """
    server, d, _v1 = _setup(tmp_path)
    rec = _leg("a", 1, 0.5)
    rec["quality"]["overhead"]["process_share"] = 0.42        # the recorded figure disagrees
    write_usage_stream(server.routines_home, [rec])
    memo.reset()

    assert _bucket(server, d)["overhead_median"] == 0.42
