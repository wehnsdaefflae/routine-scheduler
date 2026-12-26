"""What one run of a routine costs, in the context volume it processed and at list price, and over how
many of its runs that is read. The figures are the trend flag's own, so the two cannot disagree."""

from __future__ import annotations

import json
from pathlib import Path

from rsched.measures.regression import REGRESSION_WINDOW
from rsched.readmodels.costs.per_run import TYPICAL_WINDOW, cost_profile

CHEAP = 1_000_000

DEAR = 20_000_000          # 20 x CHEAP: clears BALLOON_RATIO and VOLUME_FLOOR together

SLUG = "trender"


def _leg(run_id: str, *, day: int, volume=CHEAP, depth: int = 0, turns: int = 10,
         status: str = "ok", notional=None, routine: str = SLUG) -> dict:
    return {"routine": routine, "run_id": run_id, "ts": f"2026-09-{day:02d}T02:00:00+02:00",
            "status": status, "turns": turns, "volume": volume, "depth": depth,
            "notional_cost": notional}


def _home(tmp_path: Path, legs: list[dict], *, slug: str = SLUG) -> Path:
    """The durable stream and a live routine dir, which is what claims the slug's runs as this
    routine's."""
    home = tmp_path / "routines"
    (home / slug).mkdir(parents=True)
    (home / slug / "routine.yaml").write_text("name: Trender\n", encoding="utf-8")
    control = home / ".control"
    control.mkdir()
    (control / "workflow-usage.jsonl").write_text(
        "".join(json.dumps(leg) + "\n" for leg in legs), encoding="utf-8")
    return home


def _series(volumes: list[int], *, start_day: int = 1, **kw) -> list[dict]:
    return [_leg(f"{SLUG}:2026090{i}-020000", day=start_day + i, volume=v, **kw)
            for i, v in enumerate(volumes)]


def test_what_a_run_costs_is_the_median_of_its_recent_ones(tmp_path):
    """With the dearest beside it."""
    home = _home(tmp_path, _series([1, 2, 3, 4, 5]))
    profile = cost_profile(home, SLUG)
    assert profile["runs"] == 5
    assert profile["typical"]["volume_median"] == 3
    assert profile["typical"]["volume_max"] == 5


def test_what_a_run_costs_is_its_volume_and_never_its_tokens(tmp_path):
    """`tokens` leaves the prompt cache out, so a run re-reading a huge context would look cheap: here
    the two orders disagree and the volume is the one served."""
    legs = [{**leg, "tokens": tokens} for leg, tokens in
            zip(_series([10, 20, 30]), (900, 500, 100), strict=True)]
    typical = cost_profile(_home(tmp_path, legs), SLUG)["typical"]
    assert (typical["volume_median"], typical["volume_max"]) == (20, 30)


def test_another_routines_runs_are_not_this_routines_cost(tmp_path):
    """However dear they were."""
    legs = [*_series([1, 2, 3]),
            _leg("other:20260910-020000", day=10, volume=DEAR, routine="other")]
    profile = cost_profile(_home(tmp_path, legs), SLUG)
    assert profile["runs"] == 3
    assert profile["typical"]["volume_max"] == 3


def test_an_unmeasured_run_is_no_reading_never_a_zero(tmp_path):
    """It is absent, not free: a zero would drag the median to the floor. `measured` says how many
    the figure rests on."""
    profile = cost_profile(_home(tmp_path, _series([10, None, 20])), SLUG)
    assert profile["typical"]["runs"] == 3
    assert profile["typical"]["measured"] == 2
    assert profile["typical"]["volume_median"] == 15


def test_a_malformed_volume_is_no_reading(tmp_path):
    """And the verdict beside it survives the bad row."""
    legs = _series([10, 20])
    legs.append(_leg(f"{SLUG}:20260920-020000", day=20, volume={"not": "a number"}))
    profile = cost_profile(_home(tmp_path, legs), SLUG)
    assert profile["typical"]["measured"] == 2
    assert profile["typical"]["volume_median"] == 15
    assert profile["trend"]["evaluated"] is False      # the verdict survived the bad row


def test_a_malformed_turn_count_is_no_reading_either(tmp_path):
    """The rule the volume follows, for the other number a row carries."""
    legs = _series([10, 20])
    legs[0]["turns"] = "many"
    profile = cost_profile(_home(tmp_path, legs), SLUG)
    assert profile["recent"]["runs_detail"][0]["turns"] == 0
    assert profile["typical"]["measured"] == 2


def test_the_list_price_is_read_off_the_priced_runs_alone(tmp_path):
    """A run nobody priced is not a free one: the median is the two priced runs' own, and
    `notional_priced` says so."""
    legs = _series([1, 2, 3])
    legs[0]["notional_cost"] = 0.5
    legs[2]["notional_cost"] = 1.5
    profile = cost_profile(_home(tmp_path, legs), SLUG)
    assert profile["typical"]["notional_priced"] == 2
    assert profile["typical"]["notional_median"] == 1.0


def test_the_windows_reported_are_the_ones_the_trend_judged(tmp_path):
    """The page and the flag cannot disagree about one series."""
    home = _home(tmp_path, _series([CHEAP] * 5 + [DEAR] * 5))
    profile = cost_profile(home, SLUG)
    trend = profile["trend"]
    assert trend["flagged"] is True
    assert profile["baseline"]["volume_median"] == trend["before"]["volume_median"]
    assert profile["recent"]["volume_median"] == trend["after"]["volume_median"]
    assert profile["recent"]["runs"] == REGRESSION_WINDOW


def test_too_few_runs_have_a_cost_and_no_verdict(tmp_path):
    """The verdict is the trend's own, passed through."""
    profile = cost_profile(_home(tmp_path, _series([CHEAP] * 2)), SLUG)
    assert profile["trend"]["evaluated"] is False
    assert profile["trend"]["flagged"] is False
    assert profile["typical"]["volume_median"] == CHEAP
    assert profile["baseline"]["runs"] == 0


def test_typical_reads_only_the_most_recent_runs(tmp_path):
    """An unbounded median would answer for every release the routine ever had; how many it read is
    served beside it."""
    home = _home(tmp_path, _series([99] * 5 + [1] * TYPICAL_WINDOW))
    profile = cost_profile(home, SLUG)
    assert profile["runs"] == TYPICAL_WINDOW + 5
    assert profile["typical"]["runs"] == TYPICAL_WINDOW
    assert profile["typical"]["volume_median"] == 1       # the five old dear runs are outside
    assert profile["typical"]["volume_max"] == 1
    assert profile["typical_window"] == TYPICAL_WINDOW


def test_a_routine_with_fewer_runs_than_the_window_reads_all_of_them(tmp_path):
    """And says how few they are."""
    profile = cost_profile(_home(tmp_path, _series([1, 2, 3])), SLUG)
    assert profile["runs"] == profile["typical"]["runs"] == 3
