"""A request still in flight much later is read AGAIN, so a long stall is not described by its
second two alone: the waits recorded server-side reach 44,300 ms and 32,990 ms, and each
produced exactly ONE snapshot — taken at the 2 s floor, because a request already pointed at a
snapshot was never due again — so the great majority of those seconds carried no instrument.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi import FastAPI

from helpers import tmp_server
from rsched.web.diagnostics import slowsample, slowsnapshot
from rsched.web.diagnostics.slowsample import SlowWatch


def _watch(tmp_path, **kw):
    """A watch whose own thread never fires (its cooldown has just started), so each test takes
    the readings itself and the clock under test is the ladder, not the scheduler."""
    app = FastAPI()
    app.state.server = tmp_server(tmp_path)
    app.state.slow_request_s = 2.0
    app.state.in_flight = 0
    kw.setdefault("tick_s", 0.01)
    kw.setdefault("idle_ticks", 4)
    watch = SlowWatch(app, **kw)
    app.state.slow_watch = watch
    return app, watch


def _samples(app) -> list[Path]:
    return sorted((Path(app.state.server.routines_home) / ".control"
                   / slowsnapshot.SAMPLES_DIR).glob("*.json"))


def _body(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def _age(watch, token: int, seconds: float) -> None:
    """Make one in-flight request look `seconds` old, without sleeping for it."""
    watch._live[token]["started"] = time.monotonic() - seconds


def test_a_long_wait_is_read_at_every_threshold_not_only_at_the_floor(tmp_path):
    """The item itself: a 44 s wait leaves a reading at 2 s, at 8 s and at 32 s, so the span
    that was never instrumented is covered by evidence taken DURING it."""
    app, watch = _watch(tmp_path, cooldown_s=3600.0)
    token = watch.arm("GET", "/api/questions")
    try:
        for age in (2.1, 8.1, 32.1):
            _age(watch, token, age)
            assert watch._tick() is True
        files = _samples(app)
        assert len(files) == 3, [p.name for p in files]
        elapsed = [_body(p)["trigger"]["elapsed_s"] for p in files]
        assert elapsed == sorted(elapsed), elapsed
        assert elapsed[0] >= 2.0 and elapsed[1] >= 8.0 and elapsed[2] >= 32.0, elapsed
    finally:
        watch.disarm(token)


def test_the_first_reading_does_not_wait_for_the_host_to_be_up_an_hour(tmp_path, monkeypatch):
    """A watch that has taken no reading is not inside a cooldown, however young the monotonic
    clock is: on a freshly booted host the first stall is read like any other."""
    monkeypatch.setattr(slowsample.time, "monotonic", lambda: 120.0)
    app, watch = _watch(tmp_path, cooldown_s=3600.0)
    token = watch.arm("GET", "/api/questions")
    try:
        watch._live[token]["started"] = 120.0 - 2.1
        assert watch._tick() is True
        assert len(_samples(app)) == 1
    finally:
        watch.disarm(token)


def test_each_threshold_is_read_once_not_once_per_tick(tmp_path):
    """The watcher ticks four times a second. Without a per-request record of what has already
    been read, a request sitting past 8 s would be sampled on EVERY tick — a frame walk four
    times a second against a process that is already in trouble."""
    app, watch = _watch(tmp_path, cooldown_s=3600.0)
    token = watch.arm("GET", "/api/status")
    try:
        _age(watch, token, 2.1)
        for _ in range(5):
            watch._tick()
        assert len(_samples(app)) == 1, [p.name for p in _samples(app)]
        _age(watch, token, 9.0)                   # now past the next rung
        for _ in range(5):
            watch._tick()
        assert len(_samples(app)) == 2, [p.name for p in _samples(app)]
    finally:
        watch.disarm(token)


def test_a_follow_up_names_the_reading_it_follows(tmp_path):
    """Two stacks of the same request only become a SPAN if the later one says which earlier
    reading it continues; otherwise a reader cannot tell a follow-up from a fresh stall."""
    app, watch = _watch(tmp_path, cooldown_s=3600.0)
    token = watch.arm("GET", "/api/questions")
    try:
        _age(watch, token, 2.1)
        watch._tick()
        first = _samples(app)[0]
        _age(watch, token, 8.1)
        watch._tick()
        files = _samples(app)
        assert len(files) == 2
        later = _body(files[1])
        assert later["follows"] == first.name, later
        assert later["why"] == slowsnapshot.WHY_FOLLOW_UP
        assert "follows" not in _body(first)
        assert _body(first)["why"] == slowsnapshot.WHY_FIRST
    finally:
        watch.disarm(token)


def test_the_cooldown_still_bounds_a_pile_up_to_one_first_reading(tmp_path):
    """The escalation must not reopen what the cooldown closed: many requests crossing the
    floor together still leave ONE snapshot, each pointing at it."""
    app, watch = _watch(tmp_path, cooldown_s=3600.0)
    tokens = [watch.arm("GET", p) for p in ("/api/desktops", "/api/status", "/api/questions")]
    try:
        for t in tokens:
            _age(watch, t, 2.1)
        assert watch._tick() is True
        assert watch._tick() is True          # a second tick inside the cooldown adds nothing
        assert len(_samples(app)) == 1, [p.name for p in _samples(app)]
    finally:
        pointed = [watch.disarm(t) for t in tokens]
    assert pointed == [_samples(app)[0].name] * 3, pointed


def test_an_escalation_is_not_gated_by_the_cooldown(tmp_path):
    """The gate that bounds a pile-up would silence the ladder entirely: the first reading sets
    the cooldown clock, and 8 s arrives 6 s into a 30 s cooldown. Measured on the real default,
    not a test value — this is the whole feature, and a wrong clock makes it inert.
    """
    app, watch = _watch(tmp_path, cooldown_s=slowsample.SAMPLE_COOLDOWN_S)
    token = watch.arm("GET", "/api/questions")
    try:
        _age(watch, token, 2.1)
        watch._tick()
        _age(watch, token, 8.1)               # 6 s later, deep inside a 30 s cooldown
        watch._tick()
        assert len(_samples(app)) == 2, [p.name for p in _samples(app)]
    finally:
        watch.disarm(token)


def test_a_finished_request_leaves_no_per_request_record_behind(tmp_path):
    """The in-flight register is the only thing bounding these maps: a request that completes
    must leave neither its pointer nor its ladder position, or the daemon accumulates one
    entry per slow request for the life of the process."""
    _app, watch = _watch(tmp_path, cooldown_s=3600.0)
    token = watch.arm("GET", "/api/questions")
    _age(watch, token, 8.1)
    watch._tick()
    assert watch._escalated and watch._named
    watch.disarm(token)
    assert watch._escalated == {} and watch._named == {} and watch._live == {}


NEVER = slowsnapshot.NEVER_READ


@pytest.mark.parametrize(("waited", "taken", "expected"), [
    (0.5, NEVER, None),         # under the floor: nothing is owed
    (2.5, NEVER, 2.0),          # the floor itself
    (2.5, 2.0, None),           # already read at the floor, next threshold not reached
    (9.0, 2.0, 8.0),            # the first escalation
    (40.0, 8.0, 32.0),          # the second
    (40.0, 32.0, None),         # the ladder is finite: nothing after its last rung
    (40.0, NEVER, 32.0),        # a request first seen when already deep: the HIGHEST rung,
                                # not the floor — one reading, taken where the evidence is
    (0.0, NEVER, 0.0),          # a zero floor is a REAL threshold, not an absence: the suite
                                # drives the watcher this way, and a falsy sentinel silenced it
])
def test_the_ladder_answers_which_threshold_is_owed(waited, taken, expected):
    """The cadence is one pure function of three numbers, so it can be read without a clock:
    given how long a request has waited and the last threshold it was read at, which reading
    does it owe?"""
    assert slowsnapshot.owed(waited, taken, (0.0 if waited == 0.0 else 2.0, 8.0, 32.0)) == expected
