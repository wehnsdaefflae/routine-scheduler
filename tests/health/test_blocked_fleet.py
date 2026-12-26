"""The blocked-work fold (`health.reads.blocked_fleet`, `/api/health/blocked`): what the fleet did
not do, one row per event and subject, each measured in its own unit and never added across them."""

import pytest

from health_rows import write_health
from held_clock import ago, hold_clock
from helpers import tmp_server
from rsched.core import ids
from rsched.health import log, stream
from rsched.health.log import log_health_event
from rsched.health.reads import blocked_fleet
from rsched.health.stream import MAX_WINDOW_DAYS
from rsched.health.vocab import BLOCKED_EVENTS

GAP = "no completed snapshot since the 4th"


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    hold_clock(monkeypatch, stream, log, ids)


@pytest.fixture
def server(tmp_path):
    return tmp_server(tmp_path, create=False)


def _row(event, subject, hours, detail="", **extra):
    return {"event": event, "routine": subject, "run_id": "", "ts": ago(hours),
            "detail": detail, **extra}


def test_an_instance_with_nothing_blocked_reads_zero_in_both_units(server):
    out = blocked_fleet(server)
    assert (out["incident_total"], out["standing_rows"], out["rows"]) == (0, 0, [])
    assert set(out["vocabulary"]) == set(BLOCKED_EVENTS)


def test_rows_group_by_event_and_subject_newest_first(server):
    """The newest detail is the one shown. A failed run is no blocked work: it has a page."""
    write_health(server.routines_home, [
        _row("fire_refused", "alpha", 30, "overrun"),
        _row("fire_refused", "alpha", 2, "draining"),
        _row("lane_chain_stopped", "beta", 1, "member failed"),
        _row("run_failed", "alpha", 1)])
    out = blocked_fleet(server)
    assert out["incident_total"] == 3
    assert [(r["event"], r["subject"], r["count"]) for r in out["rows"]] == [
        ("lane_chain_stopped", "beta", 1), ("fire_refused", "alpha", 2)]
    alpha = out["rows"][1]
    assert (alpha["detail"], alpha["means"]) == ("draining", BLOCKED_EVENTS["fire_refused"])
    assert (alpha["first_ts"], alpha["last_ts"]) == (ago(30), ago(2))


def test_the_window_leaves_older_events_out(server):
    """However long a window is asked for, it is held to the most a fold may read."""
    write_health(server.routines_home, [_row("lane_chain_stopped", "l-1", 24 * 30),
                                        _row("lane_fire_refused", "l-1", 5)])
    assert blocked_fleet(server, days=7)["incident_total"] == 1
    widest = blocked_fleet(server, days=10**4)
    assert (widest["window_days"], widest["incident_total"]) == (MAX_WINDOW_DAYS, 2)


@pytest.mark.parametrize(("event", "meaning"), [
    ("finish_gate_failed", "unchecked"), ("model_chain_exhausted", "model")])
def test_what_a_finished_run_page_would_hide_reaches_the_fold(server, event, meaning):
    """A gate that raised judged nothing the run claimed, and a chain with no model left stopped a
    turn that was due; neither shows on the page of a run that finished."""
    write_health(server.routines_home, [_row(event, "builder", 1, "503 auth_unavailable")])
    [row] = blocked_fleet(server)["rows"]
    assert (row["event"], row["subject"], row["count"]) == (event, "builder", 1)
    assert meaning in row["means"]


def test_an_outage_folds_to_one_row_per_routine_it_stopped(server):
    write_health(server.routines_home, [
        _row("model_chain_exhausted", slug, hours) for slug, hours in
        [("builder", 9), ("builder", 4), ("seats", 7), ("audit", 10), ("audit", 6)]])
    out = blocked_fleet(server)
    assert {r["subject"]: r["count"] for r in out["rows"]} == {"builder": 2, "seats": 1, "audit": 2}
    assert out["incident_total"] == 5


def test_a_standing_condition_reports_its_span_and_no_count(server):
    """Its writer files at most one row a day while the fact holds, so three filings of one gap are
    not three facts: a count would measure how many days the daemon was up."""
    write_health(server.routines_home,
                 [_row("backup_stale", "", hours, GAP) for hours in (120, 96, 1)])
    [row] = blocked_fleet(server)["rows"]
    assert (row["kind"], row["standing_hours"]) == ("standing", 119.0)
    assert "count" not in row


def test_an_incident_keeps_its_count_and_has_no_span(server):
    write_health(server.routines_home, [_row("fire_refused", "alpha", 30),
                                        _row("fire_refused", "alpha", 2)])
    [row] = blocked_fleet(server)["rows"]
    assert (row["kind"], row["count"]) == ("incident", 2)
    assert "standing_hours" not in row


def test_the_two_units_are_totalled_apart(server):
    """One total over both would read a long backup gap as that many refused fires, so there is
    none, and summing the rows' counts raises rather than inventing a number."""
    write_health(server.routines_home, [
        _row("fire_refused", "alpha", 5), _row("fire_refused", "alpha", 4),
        _row("backup_stale", "", 72, GAP), _row("backup_stale", "", 2, GAP),
        _row("obligation_overdue", "beta", 3)])
    out = blocked_fleet(server)
    assert (out["incident_total"], out["standing_rows"]) == (2, 2)
    assert "total" not in out
    assert {r["event"]: r["kind"] for r in out["rows"]} == {
        "fire_refused": "incident", "backup_stale": "standing", "obligation_overdue": "standing"}
    with pytest.raises(KeyError):
        sum(r["count"] for r in out["rows"])


def test_an_appended_event_is_in_the_next_read(server):
    """The memo keys on the file, so a page refreshed by an event sees it without a restart."""
    write_health(server.routines_home, [])
    assert blocked_fleet(server)["rows"] == []
    log_health_event(server.routines_home, "scheduler_tick_error", routine="", run_id="")
    assert [r["subject"] for r in blocked_fleet(server)["rows"]] == [""]


def test_the_route_serves_the_fold_and_bounds_the_window(api_client):
    c, tmp = api_client
    write_health(tmp / "routines", [
        _row("lane_chain_member_skipped", "ghost", 3, "the lane continued")])
    body = c.get("/api/health/blocked").json()
    assert (body["window_days"], body["incident_total"]) == (7, 1)
    [row] = body["rows"]
    assert (row["subject"], row["detail"]) == ("ghost", "the lane continued")
    assert body["vocabulary"][row["event"]] == row["means"]
    for days in (0, MAX_WINDOW_DAYS + 1):
        assert c.get(f"/api/health/blocked?days={days}").status_code == 422
