"""The web layer's I/O threads: one sized pool, and the share of it live streams may hold.

Every `asyncio.to_thread` in the process runs on the loop's default executor, so a run tail's
poll, over in microseconds, queues behind callers that hold their thread for seconds. A tail awaits
its reads one at a time and so holds at most one thread; capping the open sockets therefore keeps
the rest of the pool free of stream polls:

    MAX_LIVE_STREAMS + SLOW_IO_RESERVE <= POOL_WORKERS
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI

#: Worker threads for every `asyncio.to_thread` on the loop. Explicit, because asyncio's own size
#: follows the host's CPU count, and a bound that moves with the machine is not one.
POOL_WORKERS = 32

#: Threads no stream poll can hold, kept for the callers that take seconds: a build machine's SSH,
#: a provider probe, a live completion, an `rmtree`, a registry scan, an index refresh.
SLOW_IO_RESERVE = 8

#: The ceiling on concurrent live-stream sockets. Derived, so editing one number cannot break the
#: invariant above. The global bus takes a slot too, though it polls nothing: that errs on the safe
#: side for the pool, and it bounds the fan-out of each publish.
MAX_LIVE_STREAMS = POOL_WORKERS - SLOW_IO_RESERVE


class BusyError(RuntimeError):
    """The server is at its ceiling, so this socket is refused. The message is the close reason
    the client is given.
    """

    def __init__(self, ceiling: int) -> None:
        super().__init__(f"the server is at its ceiling of {ceiling} live stream sockets — "
                         f"this one will reconnect")
        self.ceiling = ceiling


class StreamGate:
    """The live-socket counter, one per app. `refused` is kept because a bound nobody can see
    reads as a bug: `/api/debug/threads` reports it.
    """

    def __init__(self, ceiling: int = MAX_LIVE_STREAMS) -> None:
        self.ceiling = ceiling
        self.live = 0
        self.refused = 0
        self._lock = threading.Lock()    # the debug sampler reads it from its own thread

    @contextlib.contextmanager
    def hold(self) -> Iterator[None]:
        """Occupy one slot for as long as the block runs, or raise `BusyError` and occupy none."""
        with self._lock:
            if self.live >= self.ceiling:
                self.refused += 1
                raise BusyError(self.ceiling)
            self.live += 1
        try:
            yield
        finally:
            with self._lock:
                self.live -= 1

    def stats(self) -> dict:
        with self._lock:
            return {"live": self.live, "ceiling": self.ceiling, "refused": self.refused}


def attach_state(app: FastAPI) -> None:
    """Give `app` its stream gate and an empty pool slot. The lifespan fills the slot, being the
    first point with a running loop.
    """
    app.state.stream_gate = StreamGate()
    app.state.io_pool = None


def install_pool(loop: asyncio.AbstractEventLoop | None = None,
                 workers: int = POOL_WORKERS) -> ThreadPoolExecutor:
    """Make every `asyncio.to_thread` on this loop run on a pool of exactly `workers` threads, and
    return it. The threads are named, so a thread dump says whose they are; the loop shuts its
    default executor down when it closes, so nothing else has to.
    """
    loop = loop or asyncio.get_running_loop()
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="rsched-io")
    loop.set_default_executor(pool)
    return pool


def pool_stats(pool: ThreadPoolExecutor | None) -> dict:
    """The pool's size, the threads it has spawned and the jobs waiting for one. A non-zero
    `queued` means I/O is waiting its turn, not that it is slow.

    Read from the executor's private attributes: it publishes none of the three.
    """
    if pool is None:   # the lifespan never ran, so asyncio's own default executor is in use
        return {"installed": False, "workers": None, "threads": None, "queued": None}
    return {"installed": True, "workers": pool._max_workers,
            "threads": len(pool._threads), "queued": pool._work_queue.qsize()}
