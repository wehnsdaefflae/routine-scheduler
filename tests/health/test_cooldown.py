"""When the stream's one writer drops a row: a standing reading is filed once per (event, routine)
per window, an incident every time, and a latch that cannot read its history silences nothing."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from health_rows import write_health
from held_clock import NOW, ago, hold_clock
from helpers import health_events
from rsched.core import ids
from rsched.daemon.watches import owed
from rsched.engine.loop.runtime import run_routine
from rsched.health import log, stream
from rsched.health.log import filed_within, log_health_event
from rsched.health.vocab import REPEAT_COOLDOWN_HOURS
from scripted_endpoint import finish
from scripted_run import TS, probe, scripted_server

COOLED = "cost_trend_degraded"
WINDOW_H = REPEAT_COOLDOWN_HOURS[COOLED]


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A routines home whose stream is written and read at `NOW`."""
    hold_clock(monkeypatch, log, stream, ids)
    write_health(tmp_path, [])
    return tmp_path


def _file(home, event=COOLED, *, routine="trender", detail="a reading"):
    log_health_event(home, event, routine=routine, run_id=f"{routine}:r1", detail=detail)


def test_a_standing_condition_is_filed_once_inside_its_window(home):
    """A run end is reached once per resume, so one condition is read again and again; the first
    reading is the one kept, whatever the later ones say."""
    for n in range(4):
        _file(home, detail=f"reading {n}")
    assert [r["detail"] for r in health_events(home, event=COOLED)] == ["reading 0"]


def test_one_routines_condition_never_silences_anothers(home):
    for slug in ("alpha", "beta", "gamma", "alpha", "beta", "gamma"):
        _file(home, routine=slug)
    assert [r["routine"] for r in health_events(home, event=COOLED)] == ["alpha", "beta", "gamma"]


def test_an_incident_is_filed_every_time(home):
    for _ in range(3):
        _file(home, "run_failed")
    assert len(health_events(home, event="run_failed")) == 3


@pytest.mark.parametrize(("hours", "filed"), [(WINDOW_H - 0.1, 1), (WINDOW_H + 0.1, 2)])
def test_the_condition_is_reported_again_once_its_window_has_passed(home, hours, filed):
    """A cooldown that never ends is a mute."""
    write_health(home, [{"ts": ago(hours), "event": COOLED, "routine": "trender"}])
    _file(home)
    assert len(health_events(home, event=COOLED)) == filed


def test_a_row_whose_stamp_names_no_instant_dates_no_window(home):
    write_health(home, [{"ts": ago(WINDOW_H + 1), "event": COOLED, "routine": "trender"},
                        {"ts": "not a date", "event": COOLED, "routine": "trender"}])
    _file(home, detail="today")
    assert health_events(home, event=COOLED)[-1]["detail"] == "today"


def test_two_finishes_of_one_degraded_routine_file_one_row(make_routine, scripted):
    """Every run end reads the cost trend again, so the reading reaches the writer at each."""
    d = make_routine(slug="trender")
    usage = d.parent / ".control" / "workflow-usage.jsonl"
    usage.parent.mkdir(parents=True, exist_ok=True)
    row = {"routine": "trender", "depth": 0, "status": "ok"}
    usage.write_text("".join(json.dumps(r) + "\n" for r in (
        [{**row, "turns": 10, "tokens": 10_000}] * 5
        + [{**row, "turns": 100, "tokens": 500_000}] * 4)), encoding="utf-8")
    scripted([probe(), finish(), probe(), finish()])
    server = scripted_server(d)
    for ts in (TS, "20260102-030405"):
        assert run_routine(d, server, run_ts=ts)[0] == "ok"
    flagged = health_events(d.parent, event=COOLED)
    assert [(r["routine"], r["window"]) for r in flagged] == [("trender", 5)]


def test_the_durable_latch_is_keyed_by_event_and_routine_and_has_an_edge(home):
    """`filed_within` is read back off the stream, so a restarted watch remembers what the last
    process filed."""
    assert not filed_within(home, "obligation_overdue", "owes", 24)
    write_health(home, [{"ts": ago(23), "event": "obligation_overdue", "routine": "owes"}])
    assert filed_within(home, "obligation_overdue", "owes", 24)
    assert not filed_within(home, "obligation_overdue", "owes", 22)
    assert not filed_within(home, "obligation_overdue", "other", 24)
    assert not filed_within(home, "answer_undelivered", "owes", 24)


def test_the_owed_watch_files_one_row_a_day_however_often_the_daemon_restarts(home, monkeypatch):
    """A latch kept on the watch object is forgotten at every boot, so the rows measured restarts
    rather than owed work."""
    monkeypatch.setattr(owed.owed_work, "overdue",
                        lambda _home, _today: {"owes": [{"id": "b1", "days": 30, "text": "x"}]})
    for other in ("_file_unowned", "_file_owed_to_operator", "_file_undelivered"):
        monkeypatch.setattr(owed.OwedWatch, other, lambda *_a, **_k: None)
    for _boot in range(5):
        owed.OwedWatch(SimpleNamespace(routines_home=home)).check(NOW.date())
    assert [r["obligations"] for r in health_events(home, event="obligation_overdue")] == [1]


def test_a_latch_that_cannot_read_its_history_files_the_event(home, monkeypatch):
    _file(home, detail="first")

    def unreadable(*_a):
        raise OSError("the stream is unreadable")

    monkeypatch.setattr(stream, "stamped", unreadable)
    assert not filed_within(home, COOLED, "trender", 24)
    _file(home, detail="second")
    assert [r["detail"] for r in health_events(home, event=COOLED)] == ["first", "second"]
