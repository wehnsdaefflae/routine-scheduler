"""What a backgrounded call spends reaches the run's budget exactly once, at a turn boundary: never
mid-turn, where a budget check would depend on thread timing, and never lost, whether the call
was delivered, abandoned or cancelled."""

import json
import threading

from background_builders import (
    STUCK_S,
    background,
    cancel,
    ends,
    join_background,
    stub_util,
)
from ctx_builders import make_ctx
from rsched.engine.background import calls
from rsched.engine.loop.run_context import BACKGROUND_THREAD_PREFIX, background_parking_key
from scripted_endpoint import finish, util
from scripted_run import run_scripted

#: Larger than anything else a scripted run spends, so it cannot be mistaken for the run's own.
SPENT = {"in": 31337, "out": 4242}


def test_the_parking_key_and_the_thread_name_are_one_constant():
    """A handler that books cannot know it is backgrounded: only its thread's name says so.
    A thread named otherwise than the reader expects would book mid-turn again, with no
    error."""
    assert calls.booking.parking_key("bg7") == f"{BACKGROUND_THREAD_PREFIX}bg7"
    assert background_parking_key() is None, "the main thread must never park its spend"

    seen: list[str | None] = []
    t = threading.Thread(target=lambda: seen.append(background_parking_key()),
                         name=calls.booking.parking_key("bg7"))
    t.start()
    t.join()
    assert seen == [f"{BACKGROUND_THREAD_PREFIX}bg7"], seen


def test_booking_parks_a_background_threads_spend_rather_than_folding_it(tmp_path):
    """The run's own thread folds a reading straight into the usage; a background thread's
    waits under its name for the collector."""
    ctx = make_ctx(tmp_path)
    ctx.add_usage({"in": 7, "out": 3})
    assert ctx.usage == {"in": 7, "out": 3}, ctx.usage

    # …and the parking half: a background thread booking onto that same context must PARK
    # under its thread name rather than fold in, so the collector books it at the boundary.
    def park():
        ctx.add_usage({"in": 11, "out": 0})

    t = threading.Thread(target=park, name="background-bg1")
    t.start()
    t.join()
    assert ctx.usage == {"in": 7, "out": 3}, "a background thread's spend folded in directly"
    assert ctx.take_deferred_usage("background-bg1") == {"in": 11}, ctx._deferred_usage


def test_a_background_calls_spend_books_once_at_the_boundary_that_collects_it(
        make_routine, scripted, monkeypatch):
    """The meter does not move while the call runs, though it has spent, and moves by what it
    spent at the boundary after it landed; the amount is recorded beside the call."""
    meter: list[int] = []
    may_spend, spent, may_land = threading.Event(), threading.Event(), threading.Event()

    def handler(action, ctx):
        if action.get("args"):
            assert may_spend.wait(STUCK_S)
            ctx.add_usage(SPENT)
            spent.set()
            assert may_land.wait(STUCK_S)
            return "spent"
        meter.append(int(ctx.meter()["tokens"]))
        if len(meter) == 1:
            may_spend.set()
            assert spent.wait(STUCK_S)
        else:
            may_land.set()
            join_background()
        return "looked"

    stub_util(monkeypatch, handler)
    _d, _ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        background(util("websearch", args=["pay"], say="Backgrounding a spending call.")),
        util("list", say="Looking at the meter while it runs."),
        util("list", say="Looking again, while it still runs."),
        util("list", say="Looking after it has landed."),
        finish()])
    assert status == "ok"
    first, second, third = meter
    total = sum(SPENT.values())
    assert second - first < total <= third - second, meter      # the turns spend a little too
    assert [p.get("usage_booked") for p in ends(events)] == [SPENT]


def test_an_abandoned_calls_spend_still_books(make_routine, scripted, monkeypatch):
    """The tokens were spent at the provider whether or not the run read the answer. Charging
    only a call that landed would make "background it and finish" free."""
    spent, release = threading.Event(), threading.Event()

    def handler(_action, ctx):
        ctx.add_usage(SPENT)
        spent.set()
        release.wait(STUCK_S)

    def finish_once_it_spent():
        assert spent.wait(STUCK_S)
        return finish()

    monkeypatch.setattr(calls, "SETTLE_SECONDS", 0.1)
    stub_util(monkeypatch, handler)
    try:
        *_, events = run_scripted(make_routine, scripted, [
            background(util("websearch", args=["x"], say="Backgrounding.")),
            finish_once_it_spent])
    finally:
        release.set()
    [lost] = ends(events)
    assert lost["abandoned"] is True and lost["usage_booked"] == SPENT


def test_a_cancelled_calls_late_spend_books_once_into_the_runs_total(
        make_routine, scripted, monkeypatch):
    """The provider answers after the cancel, when the call has left the live list. Its reading
    books at the next boundary, once however many boundaries follow, and says which loss it
    belongs to; the run's own total, which a budget is judged by, carries it."""
    release = threading.Event()

    def handler(action, ctx):
        if action["name"] == "llm-complete":
            assert release.wait(STUCK_S)
            ctx.add_usage(SPENT)
            return "an answer nobody reads"
        release.set()
        join_background()
        return "looked"

    stub_util(monkeypatch, handler)
    _d, _ep, status, run_dir, events = run_scripted(make_routine, scripted, [
        background(util("llm-complete", args=["think"], say="Backgrounding a model call.")),
        cancel("bg1"),
        util("list", say="A turn in which it finishes unread."),
        util("list", say="Another boundary."),
        util("list", say="And another."),
        finish()])
    assert status == "ok"
    [late] = [p for p in ends(events) if p.get("late_booking")]
    assert (late["handle"], late["cancelled"], late["usage_booked"]) == ("bg1", True, SPENT)
    total = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))["usage"]
    assert SPENT["in"] <= total["in"] < 2 * SPENT["in"]


def test_a_cancelled_call_that_spent_nothing_writes_no_late_booking(
        make_routine, scripted, monkeypatch):
    """Most calls spend no tokens; an event for each would hide the ones that did."""
    release = threading.Event()

    def handler(action, _ctx):
        if action.get("args"):
            assert release.wait(STUCK_S)
        else:
            release.set()
            join_background()

    stub_util(monkeypatch, handler)
    *_, events = run_scripted(make_routine, scripted, [
        background(util("websearch", args=["q"], say="Backgrounding a util.")),
        cancel("bg1"),
        util("list", say="A turn in which it finishes."),
        util("list", say="Another boundary."),
        finish()])
    [record] = ends(events)
    assert record["cancelled"] is True and "late_booking" not in record


def test_time_spent_waiting_on_a_background_call_is_the_runs_own(
        make_routine, scripted, monkeypatch):
    """The wall-clock budget is real elapsed time, so parallel fetches cannot outrun it: the
    seconds a call takes show in the meter the next turn reads."""
    clock: list[float] = []

    def handler(action, ctx):
        if action.get("args"):
            threading.Event().wait(0.3)
            return
        join_background()
        clock.append(float(ctx.meter()["wall_clock"]))

    stub_util(monkeypatch, handler)
    run_scripted(make_routine, scripted, [
        util("list", say="The clock at the start."),
        background(util("websearch", args=["slow"], say="Backgrounding a slow call.")),
        util("list", say="The clock once it landed."),
        finish()])
    assert (clock[1] - clock[0]) * 60 >= 0.3, clock
