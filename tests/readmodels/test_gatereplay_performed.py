"""The gate replay of a rule that performs an action: it reports what the engine would have
performed, under the live caps, and performs nothing."""

from __future__ import annotations

import pytest

from rsched.cli.gate_replay import _assist_line
from rsched.engine.actions import route
from rsched.engine.assists.state import MAX_PER_BOUNDARY
from rsched.library.assists import normalize_assists
from rsched.readmodels import gatereplay, gatereplay_assists
from rsched.runs.transcript import PERFORMED

FAIL = {"kind": "util", "name": "fetch", "exit": 1, "stdout": "", "stderr": "boom"}


def _acting(rule: str):
    [got], problems = normalize_assists(
        [{"id": "a", "moment": "observation", "predicate": "repeated-failure",
          "payload": "action", "line": "l",
          "perform": {"kind": "script", "name": "check", "args": ["--all"]}}], rule=rule)
    assert problems == []
    return got


def _failing(turns: int) -> list[dict]:
    return [ev for n in range(1, turns + 1) for ev in (
        {"type": "assistant_action", "turn": n, "payload": {"kind": "util", "name": "fetch"}},
        {"type": "observation", "turn": n, "payload": FAIL})]


@pytest.fixture(autouse=True)
def _nothing_dispatches(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("a replay performed an action")
    monkeypatch.setattr(route, "dispatch_action", boom)


def test_it_says_what_would_have_been_performed_and_performs_nothing():
    rows = gatereplay_assists.replay(_failing(3), [_acting("r")])
    assert [(r["would"], r["performs"]) for r in rows] == [(2, "script:check --all")]
    [total] = gatereplay_assists.totals([rows])
    assert "performs `script:check --all`; would have performed it in 1" in _assist_line(total)


def test_the_live_cap_holds_in_the_replay():
    rows = gatereplay_assists.replay(_failing(2), [_acting(f"r{n}") for n in range(4)])
    assert sum(r["would"] is not None for r in rows) == MAX_PER_BOUNDARY


def test_a_recorded_performed_action_answers_none_of_the_runs_actions():
    """It counts as fired, and leaves every turn paired with its own observation."""
    done = {"type": "observation", "payload": {
        "kind": "script", "name": "check", "exit": 1, "assists": ["r/a"],
        PERFORMED: {"by": "r/a", "point": "post-action", "action": "script:check", "line": "l"}}}
    events = [*_failing(2), done, *_failing(1)]
    [row] = gatereplay_assists.replay(events, [_acting("r")])
    assert row["did"] is True and row["would"] == 2
    assert [t.observation for t in gatereplay.turns(events)] == [FAIL] * 3
