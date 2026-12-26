"""The budget primitive (engine/budgets/ledger.py): one resource's limit and warning lines, a
ledger's first violation, warnings and remainders, and what a child is allocated of them."""

import pytest

from rsched.engine.budgets.ledger import Budget, BudgetLedger


def test_a_limit_trips_at_its_value_and_warns_at_two_lines_below_it():
    b = Budget("turns", limit=10)
    assert not b.unlimited
    assert not b.exceeded(9) and b.exceeded(10) and b.exceeded(11)
    assert b.warn_line(8) is None and b.warn_line(9) == 0.85   # warn at 0.85 * 10 = 8.5
    assert b.warn_line(10) == 0.95                               # …and the final line
    assert b.left(3) == 7 and b.left(20) == 0     # never negative


def test_an_unlimited_budget_never_trips():
    b = Budget("tokens", limit=-1)
    assert b.unlimited
    assert not b.exceeded(10**9)
    assert b.warn_line(10**9) is None
    assert b.left(10**9) is None


def _run_ledger():
    return BudgetLedger([
        Budget("turns", 60),
        Budget("total_turns", -1),
        Budget("wall_clock", 45),
        Budget("tokens", 1000),
        Budget("cost", 5),
    ])


def test_the_first_exceeded_budget_in_check_order_is_the_one_reported():
    led = _run_ledger()
    assert led.spent({"turns": 60, "tokens": 5000, "cost": 0}) == {
        "resource": "turns", "limit": 60, "message": "turn budget exhausted (60)"}
    assert led.spent({"turns": 1, "tokens": 1000, "cost": 5})["resource"] == "tokens"
    assert led.spent({"turns": 1, "tokens": 1, "cost": 0}) is None


@pytest.mark.parametrize(("meter", "line", "text"), [
    ({"turns": 55}, "turns@0.85", "~5 turns left"),              # 55 >= 0.85 * 60
    ({"turns": 57}, "turns@0.95", "~3 turns left"),
    ({"wall_clock": 40}, "wall_clock@0.85", "~5 minutes left"),
    ({"cost": 4.5}, "cost@0.85", "~$0.5 of budget left"),
])
def test_a_warning_carries_the_line_it_crossed_and_what_is_left(meter, line, text):
    """A warning is an EVENT whose text moves every turn, so the line id is what a caller
    latches on to say each crossing once."""
    assert _run_ledger().warnings(meter) == [(line, text)]


def test_every_budget_past_a_line_is_warned_of_and_none_below_it():
    led = _run_ledger()
    assert led.warnings({"turns": 50}) == []
    assert [line for line, _ in led.warnings({"turns": 55, "cost": 4.9})] == [
        "turns@0.85", "cost@0.95"]


def test_the_run_spanning_cap_is_named_apart_from_the_windows():
    """After a resume the two turn caps are different numbers, so its warning and its refusal
    name the key, say that it spans windows, and give the window's own ceiling beside it."""
    led = BudgetLedger([Budget("turns", 10), Budget("total_turns", 40)])
    assert led.warnings({"total_turns": 34}) == [
        ("total_turns@0.85",
         ("~6 turns left of max_total_turns (40 across all resume windows; "
          "this window's max_turns is 10)"))]
    refusal = led.spent({"turns": 5, "total_turns": 40})["message"]
    assert "max_total_turns" in refusal and "max_turns" in refusal.replace("max_total_turns", "")
    assert "resume window" in refusal


def test_what_is_left_of_one_resource():
    led = _run_ledger()
    assert led.remaining("tokens", {"tokens": 250}) == 750
    assert led.remaining("total_turns", {"total_turns": 999}) is None   # unlimited
    assert led.remaining("nope", {}) is None


@pytest.mark.parametrize(("ceilings", "meter", "overrides", "allocated"), [
    pytest.param({"turns": 60, "total_turns": -1, "wall_clock": 45, "tokens": 10000, "cost": 5},
                 {"turns": 20, "wall_clock": 5, "tokens": 2000, "cost": 1}, None,
                 {"turns": 20, "total_turns": -1, "wall_clock": 20, "tokens": 4000, "cost": 2},
                 id="half-of-what-is-left-and-unlimited-stays-so"),
    pytest.param({"turns": 3, "tokens": 100}, {"turns": 3, "tokens": 100}, None,
                 {"turns": 1, "tokens": 1000}, id="a-spent-parent-still-gives-the-floor"),
    pytest.param({"turns": 60}, {"turns": 0}, {"turns": 8}, {"turns": 8},
                 id="an-explicit-cap-is-absolute"),
])
def test_what_a_child_is_allocated(ceilings, meter, overrides, allocated):
    led = BudgetLedger([Budget(r, n) for r, n in ceilings.items()])
    child = led.allocate(meter, fraction=0.5, overrides=overrides)
    assert {b.resource: b.limit for b in child.budgets} == allocated
