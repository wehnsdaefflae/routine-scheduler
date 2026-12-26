"""`max_turns` bounds a resume WINDOW, not a run: status.json and the runs table say which window a
turn count belongs to, and the cap across windows is derived from the window's unless set."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.config.base import DEFAULT_BUDGETS
from rsched.engine.budgets.ledger import (
    DERIVE,
    TOTAL_TURN_MULTIPLE,
    Budgets,
    total_turn_cap,
)
from rsched.engine.budgets.turnwindow import status_budgets
from rsched.readmodels.run_view.rows import run_row
from rsched.runs.conversations import CONVERSATION_BUDGETS


def _row(*, turn: int, base_turn: int, max_turns: int) -> dict:
    """The runs-table row of a run with these counters."""
    ts = "20260923-043003"
    return run_row(SimpleNamespace(run_id=f"r:{ts}", ts=ts, state="finished", summary="ok",
                                   usage={"in": 1, "out": 2}, elapsed_s=60, turn=turn,
                                   base_turn=base_turn, max_turns=max_turns))


@pytest.mark.parametrize(("turn", "base_turn", "left", "window"),
                         [(348, 327, 179, 21), (42, 0, 158, 42)])
def test_the_budget_block_reconciles_a_windows_turns_with_its_ceiling(turn, base_turn, left,
                                                                      window):
    """A resumed run at turn 348 with 179 of 200 left contradicts itself unless the block also
    says where its window began."""
    b = status_budgets(turn=turn, base_turn=base_turn, max_turns=200, max_total_turns=600,
                       turns_left=left, wall_left_min=None, spent=None)
    assert (b["total_turns"], b["base_turn"], b["window_turns"], b["turns_left"]) == (
        turn, base_turn, window, left)
    assert (b["max_turns"], b["max_total_turns"]) == (200, 600)
    assert b["window_turns"] + b["turns_left"] == b["max_turns"]


@pytest.mark.parametrize(("turn", "base_turn", "max_turns", "window"), [
    pytest.param(348, 169, 200, {"base_turn": 169, "turns": 179, "max_turns": 200},
                 id="resumed"),
    pytest.param(42, 0, 200, None, id="never-resumed"),
    pytest.param(12, 0, 0, None, id="no-ceiling-recorded"),
])
def test_a_runs_row_names_its_window_only_when_there_is_one_to_name(turn, base_turn, max_turns,
                                                                    window):
    row = _row(turn=turn, base_turn=base_turn, max_turns=max_turns)
    assert row["turn"] == turn and row["window"] == window


@pytest.mark.parametrize(("window", "configured", "cap"), [
    (200, DERIVE, 600), (400, DERIVE, 1200),
    (200, 500, 500), (200, 50, 50),
    (200, -1, -1),          # deliberately unlimited, still honoured
    (-1, DERIVE, -1),       # three times unlimited is unlimited, never -3
])
def test_the_run_spanning_cap_is_three_windows_unless_it_is_set(window, configured, cap):
    assert TOTAL_TURN_MULTIPLE == 3
    assert total_turn_cap(window, configured) == cap
    assert Budgets.from_config({**DEFAULT_BUDGETS, "max_turns": window,
                                "max_total_turns": configured}).max_total_turns == cap


def test_a_routine_derives_the_cap_by_default_and_a_conversation_has_none():
    """An unattended resume chain is bounded without anyone setting it; a conversation's replies
    are not."""
    assert DEFAULT_BUDGETS["max_total_turns"] == DERIVE
    assert Budgets.from_config(CONVERSATION_BUDGETS).max_total_turns == -1


def test_a_resume_chain_stops_at_the_derived_cap_with_a_fresh_window():
    led = Budgets.from_config({**DEFAULT_BUDGETS, "max_turns": 200}).ledger()
    assert led.spent({"turns": 5, "total_turns": 599}) is None
    spent = led.spent({"turns": 5, "total_turns": 600})
    assert spent["resource"] == "total_turns" and spent["limit"] == 600
