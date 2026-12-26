"""What each routine spent per calendar month, off the stream that outlives the run dirs."""

import pytest

from helpers import stats_server, write_usage_stream
from rsched.readmodels.stats.spend import monthly_spend


@pytest.fixture
def server(tmp_path):
    return stats_server(tmp_path)


def _rec(ts: str, routine: str = "alpha", **fields) -> dict:
    return {"ts": ts, "routine": routine, "run_id": f"{routine}:{ts}", "depth": 0, **fields}


def test_a_months_cell_adds_up_its_runs_and_the_busiest_routine_leads(server):
    """By the latest month's volume, the whole context processed: `tokens` leaves the cache out and
    `cost` is nothing on a subscription, and here both would order the other way."""
    write_usage_stream(server.routines_home, [
        _rec("2026-06-20T10:00:00+00:00", tokens=1000, volume=90_000, notional_cost=0.4, cost=0.5),
        _rec("2026-07-01T10:00:00+00:00", tokens=3000, volume=300_000, notional_cost=1.2, cost=1.5),
        _rec("2026-07-04T10:00:00+00:00", "beta", tokens=9000, volume=9000, cost=7.0)])
    out = monthly_spend(server)
    assert out["months"] == ["2026-06", "2026-07"]
    assert out["by_routine"]["alpha"]["2026-07"] == {
        "runs": 1, "tokens": 3000, "volume": 300_000, "notional": 1.2, "unpriced_runs": 0,
        "cost": 1.5, "referrals": 0}
    assert out["by_routine"]["alpha"]["2026-06"]["tokens"] == 1000
    assert list(out["by_routine"]) == ["alpha", "beta"]


def test_a_childs_spend_is_its_parents_and_a_background_tasks_its_conversations(server):
    """A parent's usage holds its child runs' already; a detached task has no page of its own."""
    ts = "2026-07-02T10:00:00+00:00"
    write_usage_stream(server.routines_home, [
        _rec(ts, tokens=10, volume=10), _rec(ts, tokens=999, volume=999) | {"depth": 1, "run_id": "alpha#sub1"},
        _rec(ts, "bg-chat-1a2b3c4d", tokens=5, volume=5)])
    by = monthly_spend(server)["by_routine"]
    assert {slug: cells["2026-07"]["tokens"] for slug, cells in by.items()} == {
        "alpha": 10, "chat": 5}


def test_a_record_without_a_month_or_a_number_is_skipped_whole(server):
    """None of its fields is added, and a torn line costs itself."""
    write_usage_stream(server.routines_home, [
        _rec("", tokens=5), _rec("2026-07-02T10:00:00+00:00", tokens=5, volume="many"),
        _rec("2026-07-03T10:00:00+00:00", tokens=7)])
    path = server.routines_home / ".control" / "workflow-usage.jsonl"
    path.write_text(path.read_text(encoding="utf-8") + "not json\n", encoding="utf-8")
    [cell] = monthly_spend(server)["by_routine"]["alpha"].values()
    assert (cell["runs"], cell["tokens"]) == (1, 7)


def test_a_continued_run_is_one_run(server):
    """A leg's tokens and cost are its own and add up; its `referrals` is the run's running total."""
    run = {"run_id": "alpha:1", "cost": 0.25}
    write_usage_stream(server.routines_home, [
        _rec("2026-07-01T10:00:00+00:00", tokens=100, referrals=1) | run,
        _rec("2026-07-01T12:00:00+00:00", tokens=50, referrals=3) | run])
    assert monthly_spend(server)["by_routine"]["alpha"]["2026-07"] == {
        "runs": 1, "tokens": 150, "volume": 0, "notional": 0.0, "unpriced_runs": 1,
        "cost": 0.5, "referrals": 3}


def test_a_run_nobody_priced_is_counted_beside_the_sum(server):
    """0.0 beside no unpriced run is a free route; a run that used nothing is neither."""
    ts = "2026-07-01T10:00:0{}+00:00"
    write_usage_stream(server.routines_home, [
        _rec(ts.format(0), tokens=140, notional_cost=0.0), _rec(ts.format(1), tokens=140),
        _rec(ts.format(2), tokens=140, notional_cost=0.5), _rec(ts.format(3), tokens=0)])
    [cell] = monthly_spend(server)["by_routine"]["alpha"].values()
    assert (cell["runs"], cell["unpriced_runs"], cell["notional"]) == (4, 1, 0.5)


def test_an_instance_without_a_stream_has_spent_in_no_month(server):
    """An empty series."""
    assert monthly_spend(server) == {"months": [], "by_routine": {}}
