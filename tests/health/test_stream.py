"""Reading the health stream (`health.stream`, `health.reads`): its one parser, a window that moves
with the clock and compares instants, how a routine's partial finishes ended, and the newest rows."""

import json
from datetime import timedelta, timezone

import pytest

from health_rows import write_health
from held_clock import NOW, ago, hold_clock
from helpers import tmp_server
from rsched.health import stream
from rsched.health.reads import MAX_LIMIT, blocked_fleet, budget_endings, recent_events
from rsched.health.stream import health_records


@pytest.fixture
def server(tmp_path, monkeypatch):
    hold_clock(monkeypatch, stream)
    return tmp_server(tmp_path, create=False)


def _at(offset_hours, **before):
    """A stamp `before` now as a host `offset_hours` from UTC writes it: local time, its offset."""
    when = NOW - timedelta(**before)
    return when.astimezone(timezone(timedelta(hours=offset_hours))).isoformat(timespec="seconds")


def test_a_missing_stream_is_empty(server):
    assert health_records(server.routines_home) == []


def test_a_line_that_is_no_record_is_skipped(server):
    good = {"event": "fire_refused", "routine": "a", "ts": ago(1)}
    path = write_health(server.routines_home, [good])
    path.write_text(f"{json.dumps(good)}\nnot json\n\n[1,2]\n", encoding="utf-8")
    assert health_records(server.routines_home) == [good]


def test_the_window_edge_is_an_instant_whatever_offset_wrote_the_stamp(server):
    """Compared as text, the edge moves by the writer's offset: a row an hour too old, written two
    hours ahead of UTC, reads as inside, and one an hour inside, written behind it, as outside."""
    write_health(server.routines_home, [
        {"event": "fire_refused", "routine": "too-old", "ts": _at(2, days=7, hours=1)},
        {"event": "fire_refused", "routine": "inside", "ts": _at(-5, days=6, hours=23)}])
    assert [r["subject"] for r in blocked_fleet(server, days=7)["rows"]] == ["inside"]


def test_the_newest_detail_is_the_newest_instant_not_the_largest_string(server):
    """The older stamp is written further ahead of UTC, so on the wall clock it reads later."""
    older, newer = _at(3, hours=3), _at(0, hours=1)
    assert older > newer
    write_health(server.routines_home, [
        {"event": "budget_exhausted", "routine": "alpha", "ts": older, "detail": "turns 100/100"},
        {"event": "budget_exhausted", "routine": "alpha", "ts": newer, "detail": "tokens 1/1"},
        {"event": "fire_refused", "routine": "alpha", "ts": older, "detail": "overrun"},
        {"event": "fire_refused", "routine": "alpha", "ts": newer, "detail": "draining"}])
    assert budget_endings(server, "alpha")["last_detail"] == "tokens 1/1"
    [row] = blocked_fleet(server)["rows"]
    assert (row["detail"], row["first_ts"], row["last_ts"]) == ("draining", older, newer)


def test_the_window_moves_with_the_clock_while_the_file_stands_still(server, monkeypatch):
    """A fold memoized on the file alone would answer for the moment it was first computed until
    the next append: on a quiet instance, for days."""
    write_health(server.routines_home, [
        {"event": "lane_chain_stopped", "routine": "beta", "ts": ago(days=6)},
        {"event": "budget_exhausted", "routine": "beta", "ts": ago(days=6)}])
    assert blocked_fleet(server)["incident_total"] == 1
    assert budget_endings(server, "beta")["budget_exhausted"] == 1
    hold_clock(monkeypatch, stream, at=NOW + timedelta(days=2))
    assert blocked_fleet(server)["incident_total"] == 0
    assert budget_endings(server, "beta")["budget_exhausted"] == 0


def test_a_partial_finish_is_split_by_what_ended_it_and_kept_per_routine(server):
    """The usage stream files both endings as `partial`; only this stream says a budget forced one.
    `last_detail` is the newest ending's, and a finish the model chose names no budget."""
    write_health(server.routines_home, [
        {"event": "budget_exhausted", "routine": "alpha", "ts": ago(4), "detail": "turns 100/100"},
        {"event": "budget_exhausted", "routine": "alpha", "ts": ago(2), "detail": "tokens 1/1"},
        {"event": "run_partial", "routine": "alpha", "ts": ago(1)},
        {"event": "budget_exhausted", "routine": "beta", "ts": ago(1)}])
    out = budget_endings(server, "alpha")
    assert (out["budget_exhausted"], out["run_partial"], out["last_detail"]) == (2, 1, "")
    assert budget_endings(server, "gamma")["budget_exhausted"] == 0


def test_the_newest_records_are_bounded_and_say_what_they_left_out(server):
    """No window applies: an event is asked for by name, and its last row is wanted however old."""
    rows = [{"event": e, "routine": r, "ts": ago(days=400 - n), "detail": str(n)}
            for n, (e, r) in enumerate([("run_failed", "a"), ("run_partial", "a"),
                                        ("run_failed", "b"), ("run_failed", "a")])]
    write_health(server.routines_home, rows)
    out = recent_events(server, limit=2, event="run_failed")
    assert ([r["detail"] for r in out["events"]], out["total"]) == (["3", "2"], 3)
    assert [r["detail"] for r in recent_events(server, routine="a")["events"]] == ["3", "1", "0"]
    assert recent_events(server, limit=10 * MAX_LIMIT)["limit"] == MAX_LIMIT
    assert health_records(server.routines_home) == rows, "the shared list was reordered"
