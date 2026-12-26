"""The daemon's reading of itself while a request stalls: when one is owed, what the snapshot says,
which requests point at it, and that none of it costs a request anything. Most tests take the
watcher's looks themselves, on a clock they move, so a stall of any length is one line; the last
group runs the real thread.
"""

from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from pathlib import Path

import pytest
from fastapi import FastAPI

from helpers import tmp_server
from rsched.web.diagnostics import stall_snapshot, stall_watch
from rsched.web.diagnostics.stall_watch import SlowWatch
from servers import authed_client, make_test_server
from web_doubles import SteppedClock, trace_rows

THREAD = "rsched-slow-watch"


def _samples(watch) -> list[Path]:
    home = Path(watch.app.state.server.routines_home)
    return sorted((home / ".control" / stall_snapshot.SAMPLES_DIR).glob("*.json"))


def _bodies(watch) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in _samples(watch)]


def _app(tmp_path, *, slow_request_s: float) -> FastAPI:
    app = FastAPI()
    app.state.server = tmp_server(tmp_path)
    app.state.slow_request_s = slow_request_s
    app.state.in_flight = 0
    return app


@pytest.fixture
def held(tmp_path, monkeypatch):
    """(watch, clock): the production thresholds and cooldown, and a thread that never looks, so
    the test decides when each look is taken. The clock is this watch's alone: the watcher of an app
    an earlier test left behind is still looking, on the real one."""
    clock = SteppedClock()
    monkeypatch.setattr(SlowWatch, "_watch", lambda self: None)
    return SlowWatch(_app(tmp_path, slow_request_s=2.0), clock=clock.monotonic), clock


# ---- when a reading is owed ---------------------------------------------------------------


NEVER = stall_snapshot.NEVER_READ


@pytest.mark.parametrize(("waited", "taken", "expected"), [
    (0.5, NEVER, None),         # under the floor: nothing is owed
    (2.5, NEVER, 2.0),          # the floor itself
    (2.5, 2.0, None),           # already read at the floor, next threshold not reached
    (9.0, 2.0, 8.0),            # the first escalation
    (40.0, 8.0, 32.0),          # the second
    (40.0, 32.0, None),         # the ladder is finite
    (40.0, NEVER, 32.0),        # first seen when already deep: one reading, at the highest rung
    (0.0, NEVER, 0.0),          # a zero floor is a real threshold, not an absence
])
def test_the_ladder_answers_which_threshold_is_owed(waited, taken, expected):
    floor = 0.0 if waited == 0.0 else 2.0
    assert stall_snapshot.owed(waited, taken, (floor, 8.0, 32.0)) == expected


def test_a_long_wait_is_read_once_at_every_threshold(held):
    """The watcher looks four times a second. A 44 s wait leaves a reading at 2, 8 and 32 s taken
    during it, the later ones inside the cooldown the first one started, and never one per look."""
    watch, clock = held
    watch.arm("GET", "/api/questions")
    for _ in range(44):
        clock.advance(1.0)
        assert watch._tick() is True
    assert [b["trigger"]["elapsed_s"] for b in _bodies(watch)] == [2.0, 8.0, 32.0]


def test_a_request_under_the_threshold_is_never_sampled(held):
    watch, clock = held
    token = watch.arm("GET", "/api/lanes")
    clock.advance(1.99)
    assert watch._tick() is True
    assert watch.disarm(token) == ""
    assert _samples(watch) == []
    clock.advance(60.0)
    assert watch._tick() is False                       # nothing in flight, nothing owed


def test_the_first_reading_does_not_wait_for_the_host_to_be_up_an_hour(held):
    """A watch that has read nothing is in no cooldown, however young the monotonic clock is: a
    freshly booted host's first stall is read like any other."""
    watch, clock = held
    clock.now = 0.0
    watch.arm("GET", "/api/questions")
    clock.advance(2.0)
    watch._tick()
    assert len(_samples(watch)) == 1


# ---- what a snapshot says -----------------------------------------------------------------


def test_the_snapshot_names_the_trigger_both_pools_and_the_stacks(held):
    """Who held the pool while the request waited. Armed on an event loop, as the middleware arms
    it: only there can anyio's limiter be captured, and only it knows the first pool's size."""
    watch, clock = held

    async def armed() -> int:
        return watch.arm("GET", "/api/health/blocked")

    asyncio.run(armed())
    clock.advance(3.0)
    watch._tick()
    (body,) = _bodies(watch)
    assert body["trigger"] == {"method": "GET", "path": "/api/health/blocked", "elapsed_s": 3.0}
    assert (body["slow_request_s"], body["why"]) == (2.0, stall_snapshot.WHY_FIRST)
    report = body["report"]
    assert report["threadpool"]["total_tokens"] >= 1
    assert set(report["threadpool"]) >= {"total_tokens", "borrowed_tokens"}
    assert set(report["io_pool"]) >= {"installed", "workers", "threads", "queued"}
    frames = [f for t in report["threads"] for f in t["frames"]]
    assert frames and all(re.search(r":\d+ \S", f) for f in frames)
    assert "MainThread" in {t["name"] for t in report["threads"]}


def test_a_follow_up_names_the_reading_it_follows(held):
    """Two stacks of one request become a span only if the later says which reading it continues;
    otherwise a follow-up looks like a fresh stall."""
    watch, clock = held
    watch.arm("GET", "/api/questions")
    for wait in (2.0, 6.0):
        clock.advance(wait)
        watch._tick()
    first, later = _bodies(watch)
    assert (first["why"], first.get("follows")) == (stall_snapshot.WHY_FIRST, None)
    assert (later["why"], later["follows"]) == (stall_snapshot.WHY_FOLLOW_UP,
                                                _samples(watch)[0].name)


def test_one_stall_leaves_one_snapshot_and_every_victim_points_at_it(held):
    """A stall is shared, so a reading per victim would multiply the frame walk by the pile-up just
    when the process can least afford it. A request that crosses the floor a moment later is
    already listed in the snapshot: it points there and owes no reading of its own until it has
    waited long enough for the next one."""
    watch, clock = held
    paths = ["/api/desktops", "/api/llm-tasks", "/api/questions"]
    tokens = []
    for path in paths:
        tokens.append(watch.arm("GET", path))
        clock.advance(0.7)
    assert watch._tick() is True                         # only the first is over the floor
    clock.advance(2.0)
    watch._tick()                                        # now all are, inside the cooldown
    (body,) = _bodies(watch)
    assert [(r["path"], r["elapsed_s"]) for r in body["waiting"]] == list(
        zip(paths, (2.1, 1.4, 0.7), strict=True))        # longest wait first
    first = _samples(watch)[0].name
    assert [watch.disarm(t) for t in tokens[:2]] == [first] * 2
    clock.advance(6.0)                                   # the last one waits on alone, past 8 s
    watch._tick()
    assert _bodies(watch)[1]["follows"] == first
    assert watch.disarm(tokens[2]) == first


def test_the_snapshot_ring_keeps_the_newest(held):
    """A daemon stalling all night must not fill the disk."""
    watch, clock = held
    watch.keep = 3
    named = []
    for _ in range(6):
        token = watch.arm("GET", "/api/questions")
        clock.advance(stall_watch.SAMPLE_COOLDOWN_S)
        watch._tick()
        named.append(watch.disarm(token))
    assert len(set(named)) == 6
    assert [p.name for p in _samples(watch)] == named[-3:]


# ---- the pointer a request's slow row carries ---------------------------------------------


def test_the_victims_are_pointed_before_the_snapshot_appears(held, monkeypatch):
    """A request finishing between the write and the pointing would lose the one name its row
    carries."""
    watch, clock = held
    tokens = [watch.arm("GET", p) for p in ("/api/desktops", "/api/questions")]
    at_write: list[list[str]] = []
    real = stall_watch.atomic_write_json
    monkeypatch.setattr(stall_watch, "atomic_write_json", lambda path, body: (
        at_write.append([r.sample for r in watch._live.values()]), real(path, body)))
    clock.advance(2.0)
    watch._tick()
    name = _samples(watch)[0].name
    assert at_write == [[name, name]]
    assert [watch.disarm(t) for t in tokens] == [name, name]


def test_a_snapshot_that_could_not_be_written_takes_its_pointers_back(held, monkeypatch):
    watch, clock = held
    tokens = [watch.arm("GET", p) for p in ("/api/desktops", "/api/questions")]

    def refuse(path, body):
        raise OSError(30, "Read-only file system")

    monkeypatch.setattr(stall_watch, "atomic_write_json", refuse)
    clock.advance(2.0)
    watch._tick()
    assert [watch.disarm(t) for t in tokens] == ["", ""]


def test_a_snapshot_that_failed_costs_no_other_request_its_own_reading(held, monkeypatch):
    """A request that was only listed in the lost snapshot is still unread, and one that was due keeps
    the threshold it was due at."""
    watch, clock = held
    real = stall_watch.atomic_write_json

    def refuse(path, body):
        raise OSError(30, "Read-only file system")

    monkeypatch.setattr(stall_watch, "atomic_write_json", refuse)
    due = watch.arm("GET", "/api/desktops")
    clock.advance(8.0)
    listed = watch.arm("GET", "/api/questions")
    watch._tick()
    monkeypatch.setattr(stall_watch, "atomic_write_json", real)
    watch.cooldown_s = 0.0
    clock.advance(2.0)
    watch._tick()
    (body,) = _bodies(watch)
    assert body["trigger"]["path"] == "/api/questions"
    watch._tick()
    assert len(_samples(watch)) == 1
    assert watch.disarm(due) == watch.disarm(listed) == _samples(watch)[0].name


def test_a_finished_request_leaves_no_record_behind(held):
    """The register is the only thing bounding what the watch holds: an entry that outlived its
    request would grow with the life of the process."""
    watch, clock = held
    token = watch.arm("GET", "/api/questions")
    clock.advance(8.0)
    watch._tick()
    assert (watch._live[token].sample, watch._live[token].read_at) == (_samples(watch)[0].name, 8.0)
    watch.disarm(token)
    assert watch._live == {}


# ---- it never costs a request anything ----------------------------------------------------


def test_the_request_path_fails_open_without_a_watch():
    """The middleware calls these around every request, and a test app carries only part of the
    state."""
    class Bare:
        pass

    assert stall_watch.arm(Bare(), "GET", "/api/x") is None
    assert stall_watch.disarm(Bare(), None) == stall_watch.disarm(Bare(), 7) == ""


def test_a_watch_with_nowhere_to_write_records_nothing_and_raises_nothing(held):
    watch, clock = held
    watch.app.state.server = object()                    # no `routines_home`
    token = watch.arm("GET", "/api/questions")
    clock.advance(60.0)
    assert watch._tick() is True
    assert watch.disarm(token) == ""


# ---- the thread itself --------------------------------------------------------------------


def _until(ready, deadline_s: float = 20.0) -> None:
    end = time.monotonic() + deadline_s
    while not ready():
        assert time.monotonic() < end, "the watcher never got there"
        time.sleep(0.005)


def test_the_watcher_reads_a_live_stall_off_the_loop_and_retires(tmp_path):
    """It is one ordinary thread, started on demand: on its own stack in the snapshot it writes
    while the request still waits, and gone once nothing is in flight."""
    app = _app(tmp_path, slow_request_s=0.0)
    watch = SlowWatch(app, tick_s=0.005, idle_ticks=2)
    token = watch.arm("GET", "/api/llm-tasks")
    _until(lambda: _samples(watch))
    (body,) = _bodies(watch)
    assert THREAD in {t["name"] for t in body["report"]["threads"]}
    assert [r["path"] for r in body["waiting"]] == ["/api/llm-tasks"]
    thread = watch._thread
    assert thread.is_alive()
    watch.disarm(token)
    thread.join(20.0)
    assert thread not in threading.enumerate()


def test_a_request_arriving_as_the_watcher_leaves_is_still_watched(tmp_path, monkeypatch):
    """Between its last quiet look and its end the thread is alive but looks no more, so a request
    counting on it would never be read."""
    watch = SlowWatch(_app(tmp_path, slow_request_s=0.0), tick_s=0.005, idle_ticks=2)
    looks, late = [], []
    look = SlowWatch._tick

    def last_look(self) -> bool:
        busy = look(self)
        looks.append(busy)
        if looks == [False, False]:
            late.append(watch.arm("GET", "/api/late"))
        return busy

    monkeypatch.setattr(SlowWatch, "_tick", last_look)
    watch.disarm(watch.arm("GET", "/api/early"))
    _until(lambda: _samples(watch))
    assert _bodies(watch)[0]["trigger"]["path"] == "/api/late"
    thread = watch._thread
    watch.disarm(late[0])
    thread.join(20.0)
    assert watch._thread is None and not thread.is_alive()


def test_a_slow_request_row_points_at_the_snapshot_taken_while_it_ran(tmp_path):
    """Through the real app: the durable row and the snapshot are joined by name, so the store
    alone answers which endpoint, how long, under what load, and who held the pool. A request
    nothing sampled writes the same row without the pointer."""
    with authed_client(make_test_server(tmp_path)) as c:
        app = c.app
        app.state.slow_watch = None
        app.state.slow_request_s = 0.0
        c.get("/api/lanes")
        watch = app.state.slow_watch = SlowWatch(app, tick_s=0.005, idle_ticks=2)

        @app.get("/api/zz-stall")
        def _stall() -> dict:                            # it ends when it has been read
            _until(lambda: _samples(watch))
            return {"ok": True}

        assert c.get("/api/zz-stall").status_code == 200
        (row,) = trace_rows(app.state.server, kind="slow", target="/api/zz-stall")
        (unread,) = trace_rows(app.state.server, kind="slow", target="/api/lanes")
    assert row["detail"].endswith(f", sample {_samples(watch)[0].name}")
    assert _bodies(watch)[0]["trigger"]["path"] == "/api/zz-stall"
    assert re.match(r"\d+ms, GET, in_flight 0", unread["detail"])
    assert "sample" not in unread["detail"]
