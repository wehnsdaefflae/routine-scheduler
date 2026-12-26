"""What a run's own meter is held to: every ceiling trips at its limit, -1 never trips and is
inherited as -1, a cost cap meters notional dollars, and cache traffic or an earlier leg's spend
counts against none of them."""

from __future__ import annotations

import time

import pytest

from ctx_builders import make_ctx
from rsched.endpoints.usage import dollars_spent
from rsched.engine.budgets.ledger import Budgets
from rsched.engine.loop.run_context import RunContext


def _ctx(*, turn: int = 1, base_turn: int = 0, elapsed_s: float = 0.0,
         usage: dict | None = None, **ceilings: int) -> RunContext:
    """A run context carrying only what the budget checks read; every ceiling not named is
    unlimited."""
    ctx = RunContext.__new__(RunContext)
    ctx._budget_warned = set()
    ctx.budgets = Budgets(**{"max_turns": -1, "max_wall_clock_min": -1, "max_total_tokens": -1,
                             "max_child_runs": 4, "max_child_depth": 2, "ask_timeout_min": 5,
                             **ceilings})
    ctx.usage = {"in": 0, "out": 0, **(usage or {})}
    ctx.turn, ctx.budget_base_turn = turn, base_turn
    ctx._started_mono = time.monotonic() - elapsed_s
    ctx._suspended_s = 0.0
    return ctx


#: One consumption far past any finite ceiling, on every axis at once.
PAST_EVERYTHING = {"turn": 10_000, "elapsed_s": 10_000,
                   "usage": {"in": 10_000_000, "out": 5_000_000, "cost": 999.0,
                             "notional": 999.0}}


def test_an_unlimited_ceiling_never_trips_warns_or_is_halved():
    """-1 on every axis: a manual stop is the only backstop, and a child inherits unlimited
    rather than half of a negative number."""
    ctx = _ctx(**PAST_EVERYTHING)
    assert ctx.budget_spent() is None and ctx.budget_warning() is None
    assert ctx.tokens_remaining() is None and ctx.turns_remaining() is None
    child = ctx.child_budgets()
    assert (child.max_turns, child.max_wall_clock_min, child.max_total_tokens, child.max_cost,
            child.max_total_turns) == (-1, -1, -1, -1, -1)


@pytest.mark.parametrize(("ceiling", "resource", "said"), [
    ({"max_turns": 10}, "turns", "turn budget exhausted (10)"),
    ({"max_wall_clock_min": 60}, "wall_clock", "wall-clock budget exhausted"),
    ({"max_total_tokens": 1000}, "tokens", "token budget exhausted (1000)"),
    ({"max_cost": 5}, "cost", "cost budget exhausted ($5)"),
])
def test_a_finite_ceiling_trips_on_its_own_axis(ceiling, resource, said):
    spent = _ctx(**PAST_EVERYTHING, **ceiling).budget_spent()
    assert spent["resource"] == resource and said in spent["message"]


def test_the_run_spanning_cap_counts_every_resume_window():
    """`max_total_turns` bounds the turns of every window together, so it stops a run whose
    current window is nearly fresh, and says which of the two turn caps it is. A child has a
    ceiling of its own and does not inherit it."""
    spent = _ctx(turn=40, base_turn=38, max_turns=10, max_total_turns=40).budget_spent()
    assert spent["resource"] == "total_turns" and spent["limit"] == 40
    assert "max_total_turns exhausted" in spent["message"]
    assert "across all resume windows" in spent["message"]
    near = _ctx(turn=34, base_turn=34, max_turns=10, max_total_turns=40)
    assert near.budget_spent() is None
    assert "turns left of max_total_turns" in near.budget_warning()
    assert _ctx(turn=5, max_turns=10, max_total_turns=40).child_budgets().max_total_turns == -1


@pytest.mark.parametrize("usage", [
    {"notional": 6.0},                 # a subscription route reports no `cost` at all
    {"cost": 6.0},                     # billed, never priced
    {"cost": 6.0, "notional": 6.0},    # a metered adapter, whose two figures agree
])
def test_a_cost_cap_meters_notional_dollars(usage):
    """Metered off the provider's own figure alone, a cap bounded nothing on a route that
    reports none."""
    spent = _ctx(usage=usage, max_cost=5).budget_spent()
    assert spent == {"resource": "cost", "limit": 5, "message": "cost budget exhausted ($5)"}


@pytest.mark.parametrize("key", ["notional", "cost"])
def test_a_cost_cap_warns_before_it_trips(key):
    ctx = _ctx(usage={key: 4.5}, max_cost=5)
    assert ctx.budget_spent() is None
    assert "of budget left" in ctx.budget_warning()


def test_a_child_is_allocated_half_the_remaining_notional_dollars():
    """$5 cap, $3 spent: half of the $2 remainder, not half of a cap nobody saw spent."""
    assert _ctx(usage={"notional": 3.0}, max_cost=5).child_budgets().max_cost == 1


@pytest.mark.parametrize(("usage", "dollars"), [
    ({"notional": 2.5}, 2.5), ({"cost": 1.25}, 1.25), ({"cost": 1.25, "notional": 2.5}, 2.5),
    ({"in": 10, "out": 5}, 0.0), ({}, 0.0), (None, 0.0),
])
def test_dollars_spent_prefers_notional_and_falls_back_to_a_reported_cost(usage, dollars):
    assert dollars_spent(usage) == dollars


def test_cache_traffic_and_earlier_legs_count_against_no_budget(tmp_path):
    """Cache traffic is kept apart from `in`, and an earlier leg's spend is added to the total
    alone, so a token ceiling measures this window's own work."""
    ctx = make_ctx(tmp_path, turn=1)
    ctx.budgets = Budgets(max_turns=100, max_wall_clock_min=100, max_total_tokens=1000,
                          max_child_runs=4, max_child_depth=2, ask_timeout_min=5)
    ctx.add_usage({"in": 100, "out": 10, "cached_in": 9000, "cache_write": 400, "cost": 0.02})
    ctx.add_usage({"in": 50, "out": 5, "cached_in": 1000})
    assert ctx.usage == {"in": 150, "out": 15, "cached_in": 10000, "cache_write": 400,
                         "cost": 0.02}
    assert ctx.budget_spent() is None
    ctx.usage_base = {"in": 800, "out": 80, "cost": 0.10}
    total = ctx.usage_total()
    assert total["in"] == 950 and total["out"] == 95 and total["cost"] == 0.12
    assert total["cached_in"] == 10000
    assert ctx.budget_spent() is None
