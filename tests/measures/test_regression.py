"""Is a routine clearly worse than it was? Every threshold of the regression heuristic on both
sides, a window counted in runs, and a value that is no number read as no reading. The thresholds
are measurements of how much unchanged routines vary, so each case keeps the figures of a real
window and a constant that moved back into the noise goes red."""

from __future__ import annotations

import pytest

from rsched.measures.regression import (
    BALLOON_RATIO,
    FAIL_RATE_JUMP,
    MIN_RUNS,
    REGRESSION_WINDOW,
    TURNS_FLOOR,
    VOLUME_FLOOR,
    recent_trend,
    regression_flag,
)
from rsched.runs.usage_stream import reading


def _rec(status="ok", turns=10, volume=500_000, **extra):
    return {"status": status, "turns": turns, "volume": volume, **extra}


def _window(**kw):
    return [_rec(**kw) for _ in range(5)]


def test_nothing_is_judged_on_fewer_than_three_runs_a_side():
    """Fewer than MIN_RUNS on either side is a coin flip, not evidence — never judged."""
    assert MIN_RUNS == 3
    ok = [_rec() for _ in range(5)]
    assert not regression_flag(ok[: MIN_RUNS - 1], ok)["evaluated"]
    assert not regression_flag(ok, ok[: MIN_RUNS - 1])["evaluated"]
    assert regression_flag(ok[:MIN_RUNS], ok[:MIN_RUNS])["evaluated"]


def test_one_extra_failure_in_a_window_is_flake_and_two_is_a_pattern():
    """A five-run fail rate moves in steps of 0.2 and one step is ordinary variation; the bar sits
    at the second."""
    ok = _window()
    one_bad = [_rec("failed"), *_window()[1:]]
    two_bad = [_rec("failed"), _rec("aborted"), *_window()[2:]]
    assert not regression_flag(ok, one_bad)["flagged"]
    verdict = regression_flag(ok, two_bad)
    assert verdict["flagged"] and "fail rate" in verdict["reasons"][0]
    assert verdict["after"]["fail_rate"] - verdict["before"]["fail_rate"] >= FAIL_RATE_JUMP


def test_a_partial_run_counts_as_a_failure():
    """A budget-stopped (partial) run is a degradation — only status ok counts as ok."""
    before = [_rec() for _ in range(5)]
    after = [_rec("partial"), _rec("partial"), _rec(), _rec(), _rec()]
    assert regression_flag(before, after)["flagged"]


def test_at_the_smallest_window_one_failure_still_decides_nothing():
    """Three is the floor because at two a single flaky run would clear the fail-rate bar alone."""
    smallest = _window()[:MIN_RUNS]
    one_bad = [_rec("failed"), *smallest[1:]]
    assert regression_flag(smallest, one_bad, window=MIN_RUNS)["evaluated"]
    assert not regression_flag(smallest, one_bad, window=MIN_RUNS)["flagged"]


def test_turns_balloon_needs_ratio_and_floor():
    """A small routine tripling is noise under the floor; a large one growing gradually stays under
    the ratio."""
    before_small = [_rec(turns=2) for _ in range(5)]
    after_small = [_rec(turns=6) for _ in range(5)]      # 3× but +4 < TURNS_FLOOR: noise
    assert 2 * BALLOON_RATIO < 6 < 2 + TURNS_FLOOR
    assert not regression_flag(before_small, after_small)["flagged"]
    before = [_rec(turns=10) for _ in range(5)]
    after = [_rec(turns=10 * BALLOON_RATIO + TURNS_FLOOR) for _ in range(5)]
    verdict = regression_flag(before, after)
    assert verdict["flagged"] and "turns ballooned" in verdict["reasons"][0]
    # absolute growth over the floor but ratio under BALLOON_RATIO: gradual, not a flag
    before20 = [_rec(turns=20) for _ in range(5)]
    grown_but_under_ratio = [_rec(turns=20 * BALLOON_RATIO - 1) for _ in range(5)]
    assert not regression_flag(before20, grown_but_under_ratio)["flagged"]


def test_volume_balloon_needs_ratio_and_floor():
    """The ratio met on a tiny base is noise until the growth itself is over the floor."""
    before = [_rec(volume=5_000_000) for _ in range(5)]
    flagged = regression_flag(before, [_rec(volume=5_000_000 * BALLOON_RATIO) for _ in range(5)])
    assert flagged["flagged"] and "volume ballooned" in flagged["reasons"][0]
    # ratio met on a tiny base but the absolute growth is under the floor: noise
    small = [_rec(volume=100_000) for _ in range(5)]
    assert not regression_flag(small, [_rec(volume=100_000 + VOLUME_FLOOR - 1)
                                       for _ in range(5)])["flagged"]


@pytest.mark.parametrize(("field", "before", "after", "flagged"), [
    pytest.param("volume", 2_923_560, 16_825_755, True, id="the-largest-window-ever-measured"),
    pytest.param("volume", 8_562_720, 16_097_275, False, id="1.9x-is-ordinary-volume"),
    pytest.param("turns", 34, 62, False, id="1.8x-is-ordinary-turns"),
    pytest.param("volume", 4_000_000, 10_100_000, False, id="2.5x-is-the-95th-percentile"),
    pytest.param("volume", 4_000_000, 11_000_000, True, id="2.75x-is-just-over"),
])
def test_the_ratio_separates_real_growth_from_ordinary_variation(field, before, after, flagged):
    """Every window clears the absolute floor, so the ratio alone decides: it may not fall back
    into the variation unchanged routines show, nor rise past the growth it was set to catch."""
    assert after - before > (VOLUME_FLOOR if field == "volume" else TURNS_FLOOR)
    verdict = regression_flag(_window(**{field: before}), _window(**{field: after}))
    assert verdict["evaluated"] and verdict["flagged"] is flagged
    assert any(f"median {field} ballooned" in r for r in verdict["reasons"]) is flagged


def test_growth_from_an_unmeasured_half_is_decided_by_the_floor_alone():
    """Growth from no reading at all satisfies any ratio, so there the floor is the whole decision.
    """
    unmeasured = [{"status": "ok", "turns": 10, "volume": None} for _ in range(5)]
    assert regression_flag(unmeasured, _window(volume=VOLUME_FLOOR + 1))["flagged"]
    assert not regression_flag(unmeasured, _window(volume=VOLUME_FLOOR - 1))["flagged"]
    assert VOLUME_FLOOR == 2_000_000


def test_an_unmeasured_run_is_no_reading():
    """`volume: null` is left out of the median, never read as a run that cost nothing."""
    before = [*_window(volume=4_000_000)[:2], *_window(volume=None)[:3]]
    verdict = regression_flag(before, _window(volume=4_000_000))
    assert verdict["before"]["volume_median"] == 4_000_000


def test_a_volume_that_is_no_number_is_no_reading():
    """The median is the good rows' own, not one with zeroes among them; the run itself still
    counts."""
    good = [_rec(volume=4_000_000) for _ in range(2)]
    verdict = regression_flag([_rec(volume=1_000_000) for _ in range(5)],
                              [*good, *[_rec(volume={"not": "a number"}) for _ in range(3)]])

    assert verdict["evaluated"]
    assert verdict["after"]["volume_median"] == 4_000_000      # not 0, though three of five are
    assert verdict["after"]["runs"] == 5                       # the RUN still counts


def test_a_string_a_list_and_a_bool_are_no_number():
    """`reading` is the stream's one definition of a number, so no reader disagrees with another."""
    assert reading(5) == 5.0 and reading(2.5) == 2.5
    for bad in ({"a": 1}, "9000", [1], True, False, None, object()):
        assert reading(bad) is None, bad


def test_a_window_without_one_reading_flags_nothing():
    """With nothing usable the median is 0.0 and the growth test cannot fire off it."""
    bad = [_rec(volume={"a": 1}) for _ in range(5)]
    verdict = regression_flag(bad, bad)
    assert verdict["evaluated"]
    assert verdict["before"]["volume_median"] == 0 and verdict["after"]["volume_median"] == 0
    assert not verdict["flagged"]


def test_the_run_end_trend_survives_a_malformed_row():
    """The trend is read at every run's end, inside the engine: a raise there would be a finished
    run's."""
    records = [_rec(run_id=f"r{i}") for i in range(10)]
    records[-1]["volume"] = {"not": "a number"}
    trend = recent_trend(records)
    assert trend["evaluated"] and trend["window"]


def test_turns_that_are_no_number_read_as_none_taken():
    """Turns keep their absent-is-zero contract: a malformed value is an absent one."""
    verdict = regression_flag([_rec(turns=10) for _ in range(5)],
                              [_rec(turns={"a": 1}), *[_rec(turns=10) for _ in range(4)]])
    assert verdict["evaluated"] and verdict["after"]["turns_median"] == 10


def test_only_the_runs_next_to_the_change_are_compared():
    """Old failures before the change and drift long after it do not blur the verdict."""
    before = [_rec("failed") for _ in range(10)] + [_rec() for _ in range(REGRESSION_WINDOW)]
    after = [_rec() for _ in range(REGRESSION_WINDOW)] + [_rec("failed") for _ in range(10)]
    verdict = regression_flag(before, after)
    assert verdict["evaluated"] and not verdict["flagged"]
    assert verdict["before"]["runs"] == verdict["after"]["runs"] == REGRESSION_WINDOW


def test_the_trend_compares_the_last_two_windows():
    """The time-keyed reading applies the same thresholds whatever recipe ran, the only way a
    library-rule revision can register at all."""
    records = [_rec(volume=1_000_000) for _ in range(REGRESSION_WINDOW)] + \
              [_rec(volume=20_000_000) for _ in range(REGRESSION_WINDOW)]
    verdict = recent_trend(records)
    assert verdict["evaluated"] and verdict["flagged"]
    assert verdict["window"] == REGRESSION_WINDOW
    assert any("volume ballooned" in r for r in verdict["reasons"])
    assert verdict["before"]["runs"] == verdict["after"]["runs"] == REGRESSION_WINDOW


def test_the_trend_needs_two_windows_of_runs():
    """One window of history has nothing to be compared with."""
    assert not recent_trend([_rec() for _ in range(REGRESSION_WINDOW)])["evaluated"]
