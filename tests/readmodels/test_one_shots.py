"""The one-shot fires the week strip draws. The hook stream decides and the request spool is a floor
under it, so no reading can lose an armed fire; a disagreement is filed once, by request id, and a
stream that cannot be read leaves the spool's own answer. Both stores hold what their real writers
wrote."""

from datetime import timedelta
from pathlib import Path

import pytest

from held_clock import NOW, ago, hold_clock
from helpers import health_events, tmp_server
from rsched.core import ids, memo
from rsched.health import log
from rsched.readmodels import hook_activity, one_shots
from rsched.scheduling import schedule_once, scheduleproj


@pytest.fixture
def server(tmp_path, monkeypatch):
    hold_clock(monkeypatch, one_shots, hook_activity, schedule_once, ids, log)
    s = tmp_server(tmp_path)
    (s.routines_home / ".control").mkdir(parents=True, exist_ok=True)
    memo.reset()
    return s


def _arm_both(server, slug: str, *, hours: float = 2.0) -> str:
    """Arm a one-shot the way the console does: the spool record first, then its stream row."""
    rec = schedule_once.arm(server.routines_home, slug, fire_at=NOW + timedelta(hours=hours),
                            reason="re-check the seat", requested_by="test")
    scheduleproj.record_armed(server.routines_home, rec, slug)
    memo.reset()
    return str(rec["id"])


def _arm_spool_only(server, slug: str) -> str:
    """The stream's arming write failed: it is best effort by design."""
    rec = schedule_once.arm(server.routines_home, slug, fire_at=NOW + timedelta(hours=2),
                            reason="the stream write failed", requested_by="test")
    memo.reset()
    return str(rec["id"])


def _arm_stream_only(server, slug: str, hook_id: str, *, hours: float = 2.0) -> None:
    """A pending row the spool does not hold: its ending never landed."""
    scheduleproj.record_armed(server.routines_home,
                              {"id": hook_id, "fire_at": ago(-hours),
                               "reason": "the fired row never landed", "requested_by": "test",
                               "created": ago()}, slug)
    memo.reset()


def _rows(server) -> list[dict]:
    return health_events(Path(server.routines_home), event=one_shots.DIVERGED_EVENT)


def _served(server, slugs) -> dict[str, list[str]]:
    """The strip's own window: a day back, a week ahead."""
    return one_shots.week_one_shots(server, slugs, NOW - timedelta(days=1), NOW + timedelta(days=7))


def test_the_comparison_names_each_side_by_routine_and_request():
    """By request and never by instant: two requests for one minute are two, and one request read
    at two instants is one."""
    spool = {"alpha": {"so-1": "09:00", "so-2": "10:00"}, "beta": {"so-3": "09:00"}}
    stream = {"alpha": {"so-2": "10:01"}, "beta": {"so-3": "09:00", "so-4": "09:00"}}
    assert one_shots.compare(spool, stream) == (["alpha/so-1"], ["beta/so-4"])
    assert one_shots.compare(spool, spool) == ([], [])


def test_an_armed_one_shot_is_served_once_when_both_stores_hold_it(server):
    """At the instant it was armed for, and with nothing to report."""
    _arm_both(server, "alpha")
    assert _served(server, ["alpha"]) == {"alpha": [ago(-2)]}
    assert _rows(server) == []


def test_a_request_the_stream_never_recorded_is_still_served_and_is_filed(server):
    """The arming write to the stream may fail, and the fold alone would then silently drop a fire
    the daemon will make."""
    req_id = _arm_spool_only(server, "alpha")

    served = _served(server, ["alpha"])

    assert len(served["alpha"]) == 1, "the spool's fire must still be served"
    rows = _rows(server)
    assert len(rows) == 1, rows
    assert rows[0]["only_in_spool"] == 1 and rows[0]["only_in_stream"] == 0
    assert f"alpha/{req_id}" in rows[0]["detail"]
    assert rows[0]["routine"] == "" and rows[0]["run_id"] == ""


def test_a_pending_stream_row_the_spool_lost_is_served_and_is_filed(server):
    """The stream decides, so the strip draws a fire that cannot happen; the row that is filed says
    so."""
    _arm_stream_only(server, "alpha", "so-stale")

    served = _served(server, ["alpha"])

    assert len(served["alpha"]) == 1, "the stream is the served reading now"
    rows = _rows(server)
    assert len(rows) == 1, rows
    assert rows[0]["only_in_stream"] == 1 and rows[0]["only_in_spool"] == 0
    assert "alpha/so-stale" in rows[0]["detail"]
    assert "will not fire" in rows[0]["detail"], "the event must not claim the strip is right"


def test_a_fired_one_shot_is_no_divergence_at_all(server):
    """Both stores forget it: the request file is consumed and the stream gets an ending. Read off
    the arming row alone, every past fire would be reported here."""
    req_id = _arm_both(server, "alpha")
    schedule_once.cancel(server.routines_home, "alpha", req_id)
    scheduleproj.record_event(server.routines_home, hook_id=req_id, event="fired")
    memo.reset()

    served = _served(server, ["alpha"])

    assert served["alpha"] == []
    assert _rows(server) == []


def test_where_the_two_stores_hold_one_request_at_two_instants_the_stream_answers(server):
    """The spool keeps whatever the arming side wrote; the strip draws the stream's."""
    rec = schedule_once.arm(server.routines_home, "alpha", fire_at=NOW + timedelta(hours=2),
                            reason="the spool's instant", requested_by="test")
    _arm_stream_only(server, "alpha", str(rec["id"]), hours=5)
    assert _served(server, ["alpha"]) == {"alpha": [ago(-5)]}
    assert _rows(server) == []


def test_a_stream_that_cannot_be_read_leaves_the_spools_answer(server, monkeypatch):
    """Not an empty strip, and no divergence either: one reading is missing, not disagreeing."""
    _arm_both(server, "alpha")
    _arm_spool_only(server, "beta")

    def unreadable(*_a, **_k):
        raise RuntimeError("the stream is unreadable")

    monkeypatch.setattr(one_shots, "stream_fires", unreadable)
    assert _served(server, ["alpha", "beta"]) == {"alpha": [ago(-2)], "beta": [ago(-2)]}
    assert _rows(server) == []


def test_a_routine_with_no_one_shot_at_all_still_has_a_key(server):
    """The route reads the answer by slug, and a missing key would be a routine the strip forgot."""
    served = _served(server, ["alpha", "beta"])

    assert served == {"alpha": [], "beta": []}


def test_a_standing_disagreement_is_one_row_not_one_per_read(server):
    """The strip is polled, so a condition that simply stands is held to one row by the health log.
    """
    _arm_spool_only(server, "alpha")

    for _ in range(4):
        _served(server, ["alpha"])

    assert len(_rows(server)) == 1


@pytest.mark.parametrize("hours", [24 * 60, -72])
def test_a_fire_outside_the_window_is_neither_served_nor_compared(server, hours):
    """Months out, or overdue since before the strip's first day: the pending fold hands back every
    overdue one however old, and that is no disagreement about this week."""
    if hours > 0:
        _arm_both(server, "alpha", hours=hours)
    else:
        _arm_stream_only(server, "alpha", "so-ancient", hours=hours)
    assert _served(server, ["alpha"]) == {"alpha": []}
    assert _rows(server) == []
