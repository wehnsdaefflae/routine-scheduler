"""A run that finished in several legs is ONE run to every reading over the usage stream. A leg's
turns are cumulative and its volume is its own, so counting legs would halve a routine's cost,
double its runs and make every continued routine look like it changed."""

from __future__ import annotations

from helpers import tmp_server, write_usage_stream
from rsched.core import memo
from rsched.measures.regression import REGRESSION_WINDOW, recent_trend
from rsched.measures.run_health import routine_health
from rsched.runs.usage_stream import fold_legs
from usage_rows import commit_recipe


def test_cumulative_fields_take_the_last_leg_and_per_leg_fields_sum():
    """The two halves of a usage record disagree about which they are: turns are cumulative across
    legs, tokens and cost are each leg's own."""
    legs = [
        {"run_id": "r1", "turns": 100, "tokens": 40_000, "cost": 0.1, "status": "ok",
         "utils": {"fetch": {"ok": 1}}, "referrals": 1, "asks_deferred": 1,
         "compression": {"applied": 2, "ms": 10.0}},
        {"run_id": "r1", "turns": 148, "tokens": 2_080, "cost": 0.0, "status": "ok",
         "utils": {"fetch": {"ok": 3}}, "referrals": 2, "asks_deferred": 1,
         "compression": {"applied": 1, "ms": 5.0}},
        {"run_id": "r2", "turns": 50, "tokens": 9_000, "cost": 0.0, "status": "ok"},
    ]
    folded = fold_legs(legs)
    assert len(folded) == 2
    # the cumulative fields take the LAST leg's value, the per-leg fields SUM
    assert folded[0]["turns"] == 148
    assert folded[0]["tokens"] == 42_080
    assert abs(folded[0]["cost"] - 0.1) < 1e-9
    assert folded[0]["utils"] == {"fetch": {"ok": 3}}
    assert (folded[0]["referrals"], folded[0]["asks_deferred"]) == (2, 1)
    assert folded[0]["compression"] == {"applied": 3, "ms": 15.0}
    assert folded[1]["turns"] == 50 and "compression" not in folded[1]
    # order is by first appearance — every caller slices these by recency
    assert [r["run_id"] for r in folded] == ["r1", "r2"]


def test_the_leg_fold_never_raises_on_a_malformed_number():
    """Every usage reader shares this fold behind one memo, so a raise here would take the stats,
    the routine page and the cost trend down together."""
    folded = fold_legs([{"run_id": "r1", "tokens": "lots", "cost": None,
                         "compression": {"applied": "two"}},
                        {"run_id": "r1", "tokens": 5, "cost": 0.5,
                         "compression": {"applied": 1}}])
    assert folded == [{"run_id": "r1", "tokens": 5, "cost": 0.5, "compression": {"applied": 1}}]


def test_a_steady_routine_does_not_flag_because_its_runs_were_continued():
    """Its cost per run never moved; only short continuation legs were added."""
    def run(rid, turns, volume, legs=1):
        out = [{"run_id": rid, "turns": turns, "volume": volume, "status": "ok", "depth": 0}]
        if legs > 1:   # a continuation: cumulative turns, a small per-leg volume
            out.append({"run_id": rid, "turns": turns + 2, "volume": 200_000,
                        "status": "ok", "depth": 0})
        return out

    steady = []
    for i in range(5):
        steady += run(f"a{i}", 100, 5_000_000)
    for i in range(5):
        steady += run(f"b{i}", 100, 5_000_000, legs=2)

    assert recent_trend(steady)["flagged"] is False, (
        "a routine whose per-run cost is flat must not flag because its later runs were "
        "continued — that is the alarm everyone learns to ignore")
    # and it must reach that verdict on a full window of RUNS, not be saved by a window too
    # small to judge: a negative assertion alone cannot tell those two apart
    verdict = recent_trend(steady)
    assert verdict["evaluated"], "the verdict must be a judgment, not an abstention"
    assert verdict["before"]["runs"] == verdict["after"]["runs"] == REGRESSION_WINDOW


def test_the_trend_window_counts_runs():
    """A run that finished several times must not spend the window on its own bookkeeping."""
    records = []
    for i in range(10):
        volume = 1_000_000 if i < 5 else 20_000_000
        # two legs under ONE run_id: `turns` is cumulative, `volume` per-leg (fold_legs)
        records.append({"run_id": f"r{i}", "status": "ok", "turns": 40, "volume": volume // 2})
        records.append({"run_id": f"r{i}", "status": "ok", "turns": 80, "volume": volume // 2})

    verdict = recent_trend(records)
    assert verdict["before"]["runs"] == REGRESSION_WINDOW, (
        f"the 'before' side holds {verdict['before']['runs']} runs, not "
        f"{REGRESSION_WINDOW} — the window was sliced in legs")
    assert verdict["after"]["runs"] == REGRESSION_WINDOW, (
        f"the 'after' side holds {verdict['after']['runs']} runs, not "
        f"{REGRESSION_WINDOW} — the window was sliced in legs")
    assert verdict["evaluated"], "a routine with 10 real runs of history must be judged"
    assert verdict["flagged"] and any("volume ballooned" in r for r in verdict["reasons"])
    # the fold summed the per-leg volume back into whole runs
    assert verdict["before"]["volume_median"] == 1_000_000
    assert verdict["after"]["volume_median"] == 20_000_000


def test_a_versions_figures_are_per_run(tmp_path):
    """The runs, the fail rate and both medians of the per-version table."""
    server = tmp_server(tmp_path)
    d = server.routines_home / "gitr"
    commit_recipe(d, "# v1\n", date="2026-07-01T10:00:00+00:00")
    write_usage_stream(server.routines_home, [
        {"routine": "gitr", "run_id": "gitr:a", "depth": 0, "status": "ok",
         "turns": 10, "volume": 3_000_000, "ts": "2026-07-01T07:00:00+00:00"},
        {"routine": "gitr", "run_id": "gitr:a", "depth": 0, "status": "ok",
         "turns": 14, "volume": 200_000, "ts": "2026-07-01T08:00:00+00:00"},
        {"routine": "gitr", "run_id": "gitr:b", "depth": 0, "status": "ok",
         "turns": 10, "volume": 3_000_000, "ts": "2026-07-02T07:00:00+00:00"},
        {"routine": "gitr", "run_id": "gitr:b", "depth": 0, "status": "ok",
         "turns": 12, "volume": 200_000, "ts": "2026-07-02T08:00:00+00:00"},
        {"routine": "gitr", "run_id": "gitr:c", "depth": 0, "status": "ok",
         "turns": 10, "volume": 3_000_000, "ts": "2026-07-03T07:00:00+00:00"},
    ])
    memo.reset()

    h = routine_health(server, d, "gitr")
    bucket = next(b for b in h["versions"] if b["runs"])
    assert bucket["runs"] == 3, (
        f"the bucket reports {bucket['runs']} runs for 3 runs of 5 legs — it counted legs")
    assert bucket["ok"] == 3
    # the per-leg volume folded back into whole runs, so the median is a run's real cost
    assert bucket["volume_median"] == 3_200_000
    # `turns` is cumulative across legs: the last leg's value is the run's total
    assert bucket["turns_median"] == 12


def test_a_continued_partial_is_not_one_failure_and_one_success(tmp_path):
    """Only the final leg's status is the run's outcome: counted by legs, one run would move the
    fail rate in both directions at once."""
    server = tmp_server(tmp_path)
    d = server.routines_home / "gitr"
    commit_recipe(d, "# v1\n", date="2026-07-01T10:00:00+00:00")
    write_usage_stream(server.routines_home, [
        {"routine": "gitr", "run_id": "gitr:x", "depth": 0, "status": "partial",
         "turns": 10, "volume": 2_000_000, "ts": "2026-07-01T07:00:00+00:00"},
        {"routine": "gitr", "run_id": "gitr:x", "depth": 0, "status": "ok",
         "turns": 18, "volume": 500_000, "ts": "2026-07-01T09:00:00+00:00"},
    ])
    memo.reset()

    h = routine_health(server, d, "gitr")
    bucket = next(b for b in h["versions"] if b["runs"])
    assert bucket["runs"] == 1
    assert (bucket["ok"], bucket["partial"]) == (1, 0), (
        "the continued run ended ok; its earlier partial leg is not a second outcome")
    assert bucket["fail_rate"] == 0.0
