"""A routine's outcome against its cost over a window of weeks, read off what the engine measured after each
run: nothing the routine says about itself is in it."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from helpers import write_usage_stream
from rsched.config.outcome import OutcomeConfig
from rsched.measures.outcome_series import review

NOW = datetime(2026, 10, 29, tzinfo=UTC)


def _run(day: int, values: dict | None = None, *, volume: int = 100, **fields: object) -> dict:
    return {"ts": f"2026-10-{day:02d}T07:00:00+00:00", "routine": "alpha", "depth": 0,
            "run_id": f"alpha:202610{day:02d}-070000", "status": "ok", "turns": 5,
            "volume": volume, "outcome_measures": {"values": values or {}}, **fields}


def _review(home, *runs: dict, weeks: int = 4, **measure: str) -> dict:
    (home / "alpha").mkdir(parents=True)
    write_usage_stream(home, list(runs))
    contract = OutcomeConfig.model_validate(
        {"principal": "operator", "measures": [{"id": "m", "label": "what it is for", **measure}]})
    return review(home, SimpleNamespace(slug="alpha", outcome=contract), weeks=weeks, now=NOW)


@pytest.mark.parametrize(("measure", "first", "last", "change", "per_unit"), [
    pytest.param({}, 1, 3, 2, 100, id="a-count-that-rose"),
    pytest.param({}, 3, 1, -2, None, id="a-count-that-fell-made-no-progress"),
    pytest.param({}, 2, 2, 0, None, id="a-count-that-stood-has-no-price"),
    pytest.param({"better": "lower"}, 3, 1, -2, 100, id="lower-is-the-progress"),
    pytest.param({"kind": "level"}, 1, 3, 2, None, id="a-level-has-no-unit")])
def test_a_measure_moved_by_its_last_less_its_first_reading(tmp_path, measure, first, last, change,
                                                            per_unit):
    """And a unit of a count's progress cost its share of the window's volume; none without progress,
    which is what a review is read for."""
    [m] = _review(tmp_path, _run(10, {"m": first}), _run(20, {"m": last}), **measure)["measures"]
    assert (m["first"], m["last"], m["change"], m["per_unit"]) == (first, last, change, per_unit)


def test_one_reading_is_no_change_and_a_failed_one_no_reading(tmp_path):
    """Neither is a zero; and what the run claims for itself is nowhere in it."""
    out = _review(tmp_path, _run(10, {"m": 7}), _run(
        20, outcome_measures={"error": "the script failed"}, status="ok", quality={"met": 9}))
    [m] = out["measures"]
    assert (m["readings"], m["first"], m["last"], m["change"]) == (1, 7, 7, None)
    assert (out["unreadable_runs"], out["cost"]["runs"]) == (1, 2)
    assert [(r["values"], r["error"]) for r in out["series"]] == [
        ({"m": 7}, None), ({}, "the script failed")]


def test_only_the_routines_own_runs_inside_the_window_are_summed(tmp_path):
    """A child run is part of its parent's cost, and another routine's is not this one's."""
    out = _review(tmp_path, _run(1, {"m": 0}), _run(20, {"m": 4}, volume=30),
                  _run(21, {"m": 9}, depth=1), _run(22, {"m": 9}, routine="beta",
                                                    run_id="beta:20261022-070000"),
                  _run(23, {"m": 5}, volume=50), weeks=2)
    assert (out["measures"][0]["first"], out["measures"][0]["last"]) == (4, 5)
    assert (out["cost"]["runs"], out["cost"]["volume"]) == (2, 80)


def test_a_routine_without_a_contract_is_undeclared_and_still_has_a_cost(tmp_path):
    """A review of it shows what it spends for nothing anybody named."""
    (tmp_path / "alpha").mkdir()
    write_usage_stream(tmp_path, [_run(20)])
    out = review(tmp_path, SimpleNamespace(slug="alpha", outcome=None), now=NOW)
    assert (out["declared"], out["measures"], out["cost"]["volume"]) == (False, [], 100)
