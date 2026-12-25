"""What does ONE run of this routine cost, and over how many of its runs is that read?"""

from __future__ import annotations

import json
from pathlib import Path

from rsched.measures.regression import REGRESSION_WINDOW
from rsched.readmodels.costs.per_run import TYPICAL_WINDOW, cost_profile

CHEAP = 1_000_000
DEAR = 20_000_000          # 20× CHEAP: clears BALLOON_RATIO and VOLUME_FLOOR together
SLUG = "trender"


def _leg(run_id: str, *, day: int, volume=CHEAP, depth: int = 0, turns: int = 10,
         status: str = "ok", notional=None, routine: str = SLUG) -> dict:
    return {"routine": routine, "run_id": run_id, "ts": f"2026-09-{day:02d}T02:00:00+02:00",
            "status": status, "turns": turns, "volume": volume, "depth": depth,
            "notional_cost": notional}


def _home(tmp_path: Path, legs: list[dict], *, slug: str = SLUG) -> Path:
    """A fake routines home: the durable stream plus a live routine dir, which is what
    `incarnations.live_runs` needs to claim the slug's runs as this routine's.
    """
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


# --- the per-run reading ------------------------------------------------------------------

def test_typical_names_what_a_run_of_this_routine_costs(tmp_path):
    """The headline figure: the median over its recent runs, not over a flagged window."""
    home = _home(tmp_path, _series([1, 2, 3, 4, 5]))
    profile = cost_profile(home, SLUG)
    assert profile["runs"] == 5
    assert profile["typical"]["volume_median"] == 3
    assert profile["typical"]["volume_max"] == 5


def test_another_routines_runs_are_not_this_routines_cost(tmp_path):
    legs = [*_series([1, 2, 3]),
            _leg("other:20260910-020000", day=10, volume=DEAR, routine="other")]
    profile = cost_profile(_home(tmp_path, legs), SLUG)
    assert profile["runs"] == 3
    assert profile["typical"]["volume_max"] == 3


def test_an_unmeasured_run_is_no_reading_never_a_zero(tmp_path):
    """A null volume must not drag the median to the floor — it is absent, not free."""
    profile = cost_profile(_home(tmp_path, _series([10, None, 20])), SLUG)
    assert profile["typical"]["runs"] == 3
    assert profile["typical"]["measured"] == 2
    assert profile["typical"]["volume_median"] == 15


def test_a_malformed_volume_is_skipped_as_a_reading(tmp_path):
    """One bad row never 500s a dashboard and never counts as 0 (monthly_spend's own rule)."""
    legs = _series([10, 20])
    legs.append(_leg(f"{SLUG}:20260920-020000", day=20, volume={"not": "a number"}))
    profile = cost_profile(_home(tmp_path, legs), SLUG)
    assert profile["typical"]["measured"] == 2
    assert profile["typical"]["volume_median"] == 15
    assert profile["trend"]["evaluated"] is False      # the verdict survived the bad row


def test_notional_cost_is_carried_and_counted_separately(tmp_path):
    legs = _series([1, 2, 3])
    legs[0]["notional_cost"] = 0.5
    legs[2]["notional_cost"] = 1.5
    profile = cost_profile(_home(tmp_path, legs), SLUG)
    assert profile["typical"]["notional_priced"] == 2
    assert profile["typical"]["notional_median"] == 1.0


# --- one heuristic, not two ----------------------------------------------------------------

def test_median_agrees_with_the_flags_median(tmp_path):
    """The whole point of extending rather than adding: the windows this module reports are
    the pair `recent_trend` judged, so the page and the profile can never disagree.
    """
    home = _home(tmp_path, _series([CHEAP] * 5 + [DEAR] * 5))
    profile = cost_profile(home, SLUG)
    trend = profile["trend"]
    assert trend["flagged"] is True
    assert profile["baseline"]["volume_median"] == trend["before"]["volume_median"]
    assert profile["recent"]["volume_median"] == trend["after"]["volume_median"]
    assert profile["recent"]["runs"] == REGRESSION_WINDOW


def test_the_trend_verdict_is_passed_through_not_re_derived(tmp_path):
    """Too few runs to judge: the profile still reports cost, and reports `evaluated` false
    rather than inventing a verdict of its own.
    """
    profile = cost_profile(_home(tmp_path, _series([CHEAP] * 2)), SLUG)
    assert profile["trend"]["evaluated"] is False
    assert profile["trend"]["flagged"] is False
    assert profile["typical"]["volume_median"] == CHEAP
    assert profile["baseline"]["runs"] == 0


# --- the reading is BOUNDED to recent runs -------------------------------------------------

def test_typical_reads_only_the_most_recent_runs(tmp_path):
    """An unbounded median answers for every release the routine ever had, and never leaves
    behind what an old defect wrote. `typical` reads the last `TYPICAL_WINDOW` runs and says
    how many that was."""
    home = _home(tmp_path, _series([99] * 5 + [1] * TYPICAL_WINDOW))
    profile = cost_profile(home, SLUG)
    assert profile["runs"] == TYPICAL_WINDOW + 5
    assert profile["typical"]["runs"] == TYPICAL_WINDOW
    assert profile["typical"]["volume_median"] == 1       # the five old dear runs are outside
    assert profile["typical"]["volume_max"] == 1
    assert profile["typical_window"] == TYPICAL_WINDOW


def test_a_routine_with_fewer_runs_than_the_window_reads_all_of_them(tmp_path):
    profile = cost_profile(_home(tmp_path, _series([1, 2, 3])), SLUG)
    assert profile["runs"] == profile["typical"]["runs"] == 3


def test_the_profile_no_longer_carries_the_accounting_verdict(tmp_path):
    """The keys the R3112 machinery served are gone with it: a consumer that still read them
    would render a verdict about a window that can no longer hold an understated run."""
    profile = cost_profile(_home(tmp_path, _series([1, 2, 3])), SLUG)
    assert "integrity" not in profile
    assert "mixed_accounting" not in profile
    assert "understated" not in profile["recent"]["runs_detail"][0]


def test_a_malformed_turn_count_is_no_reading_either(tmp_path):
    """The rule the volume follows, for the other number a row carries: one bad row must not
    take the whole profile down.
    """
    legs = _series([10, 20])
    legs[0]["turns"] = "many"
    profile = cost_profile(_home(tmp_path, legs), SLUG)
    assert profile["recent"]["runs_detail"][0]["turns"] == 0
    assert profile["typical"]["measured"] == 2
