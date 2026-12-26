"""The web layer's own I/O threads and the ceiling on live streams derived from their number, so that
open tabs can never hold every thread a slow read needs.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading

import pytest
from starlette.websockets import WebSocketDisconnect

from rsched.web.live import ioload, streams


def test_the_ceiling_reserves_threads_no_stream_poll_can_ever_hold():
    """Derived, so the invariant cannot be broken by editing one number."""
    assert ioload.MAX_LIVE_STREAMS == ioload.POOL_WORKERS - ioload.SLOW_IO_RESERVE
    assert ioload.SLOW_IO_RESERVE >= 6     # the six slow call sites named beside the constant
    assert ioload.StreamGate().ceiling == ioload.MAX_LIVE_STREAMS > 0


async def test_the_installed_pool_is_what_to_thread_runs_on_and_queues_past_its_size():
    """With two workers, two jobs run and a third waits in the queue. The pool is named, so a thread
    dump can say which thread is held."""
    loop = asyncio.get_running_loop()
    # restored by assignment, not set_default_executor: that setter raises TypeError on None,
    # which is what a loop that has not run a to_thread call yet holds
    previous = loop._default_executor
    pool = ioload.install_pool(loop, workers=2)
    release = threading.Event()
    names: list[str] = []
    two_running = asyncio.Event()

    def note_start() -> None:                  # on the loop thread
        if len(names) >= 2:
            two_running.set()

    def job() -> None:                         # on a pool thread
        names.append(threading.current_thread().name)
        loop.call_soon_threadsafe(note_start)
        release.wait(5)

    try:
        tasks = [asyncio.ensure_future(asyncio.to_thread(job)) for _ in range(3)]
        # The loop runs all three submissions before it processes a call_soon_threadsafe
        # callback, so every job is in the pool by the time this returns.
        await asyncio.wait_for(two_running.wait(), 5)
        assert len(names) == 2                 # two got a thread; the third did NOT
        assert ioload.pool_stats(pool) == {"installed": True, "workers": 2,
                                           "threads": 2, "queued": 1}
        release.set()                          # free the two, and the queued job runs
        await asyncio.wait_for(asyncio.gather(*tasks), 5)
        # the queued job got a thread once one came free — the bound delays, never drops
        assert len(names) == 3
        assert ioload.pool_stats(pool)["queued"] == 0
    finally:
        release.set()
        loop._default_executor = previous
        pool.shutdown(wait=True)
    assert all(n.startswith("rsched-io") for n in names), names


def test_pool_stats_reports_the_absence_of_an_installed_pool():
    """An app whose lifespan never started runs on asyncio's own executor; no number is made up."""
    assert ioload.pool_stats(None) == {"installed": False, "workers": None,
                                       "threads": None, "queued": None}


def test_the_gate_admits_exactly_its_ceiling_then_refuses():
    """The refusal is counted too: a bound nobody can see reads as a bug."""
    gate = ioload.StreamGate(ceiling=3)
    with contextlib.ExitStack() as stack:
        for expected in range(1, 4):
            stack.enter_context(gate.hold())
            assert gate.live == expected
        with pytest.raises(ioload.BusyError) as exc:
            stack.enter_context(gate.hold())
        assert exc.value.ceiling == 3
        assert "3 live stream sockets" in str(exc.value)
        assert gate.live == 3           # a refused socket occupies nothing
        assert gate.stats() == {"live": 3, "ceiling": 3, "refused": 1}
    assert gate.stats() == {"live": 0, "ceiling": 3, "refused": 1}


def test_a_released_slot_is_reusable_and_an_error_inside_releases_it():
    """Leaked slots would bring the ceiling down to zero over a day of dropped tabs."""
    gate = ioload.StreamGate(ceiling=1)
    with gate.hold(), pytest.raises(ioload.BusyError), gate.hold():
        pass
    with gate.hold():                   # the first slot came back
        pass
    with pytest.raises(ValueError), gate.hold():
        raise ValueError("the stream failed")
    assert gate.live == 0
    with gate.hold():                   # still usable after a failure inside the block
        assert gate.live == 1
    assert gate.stats() == {"live": 0, "ceiling": 1, "refused": 1}


class _WatchedGate(ioload.StreamGate):
    """A gate that says when the server took its slot and when it gave it back."""

    def __init__(self, ceiling: int) -> None:
        super().__init__(ceiling)
        self.taken = threading.Event()
        self.freed = threading.Event()

    @contextlib.contextmanager
    def hold(self):
        try:
            with super().hold():
                self.taken.set()
                yield
        finally:
            self.freed.set()


def _close_and_wait(ws, gate: _WatchedGate) -> None:
    """Close from the client and wait until the server has left its slot — so the session's
    exit finds a finished task instead of cancelling one mid-close."""
    gate.freed.clear()
    ws.close()
    assert gate.freed.wait(10), "the server never released its slot after the close"


def test_a_live_socket_holds_a_slot_for_its_whole_life(api_client):
    """So the ceiling bounds the sockets open at once, not the connections per minute."""
    c, _ = api_client
    gate = _WatchedGate(ceiling=2)
    c.app.state.stream_gate = gate
    ticket = c.post("/api/stream-ticket").json()["ticket"]

    with c.websocket_connect(f"/api/events?ticket={ticket}") as ws:
        assert gate.taken.wait(10), "the server never took a slot for the open socket"
        assert gate.stats() == {"live": 1, "ceiling": 2, "refused": 0}
        _close_and_wait(ws, gate)
    assert gate.stats() == {"live": 0, "ceiling": 2, "refused": 0}


def test_a_socket_past_the_ceiling_is_closed_busy_and_the_slot_is_reusable(api_client):
    """Admitted first, then told honestly why: the console reconnects on that code."""
    c, _ = api_client
    gate = _WatchedGate(ceiling=1)
    c.app.state.stream_gate = gate

    def ticket() -> str:
        return c.post("/api/stream-ticket").json()["ticket"]

    with gate.hold():                       # the one slot is taken, as by a live tail
        with (c.websocket_connect(f"/api/events?ticket={ticket()}") as ws,
              pytest.raises(WebSocketDisconnect) as exc):
            ws.receive_json()
        assert exc.value.code == streams.CLOSE_BUSY == 4429
        assert exc.value.reason == ("the server is at its ceiling of 1 live stream sockets — "
                                    "this one will reconnect")
        assert gate.live == 1               # the refused socket occupied nothing
    assert gate.stats() == {"live": 0, "ceiling": 1, "refused": 1}

    # the freed slot is reusable: the next socket is served, not refused
    gate.taken.clear()
    with c.websocket_connect(f"/api/events?ticket={ticket()}") as ws:
        assert gate.taken.wait(10), "the freed slot was not given to the next socket"
        assert gate.live == 1
        _close_and_wait(ws, gate)
    assert gate.stats() == {"live": 0, "ceiling": 1, "refused": 1}


def test_debug_threads_reports_the_io_pool_and_the_stream_gate(api_client):
    """And anyio's limiter beside them, which bounds the sync handlers: a different pool."""
    c, _ = api_client
    c.app.state.stream_gate = ioload.StreamGate(ceiling=4)
    body = c.get("/api/debug/threads").json()
    assert body["streams"] == {"live": 0, "ceiling": 4, "refused": 0}
    assert body["threadpool"]["total_tokens"] >= 1       # the anyio limiter, still reported
    assert body["io_pool"] == {"installed": True, "workers": ioload.POOL_WORKERS,
                               "threads": body["io_pool"]["threads"],
                               "queued": 0}
