"""What the daemon's threads are doing right now: every stack, and how full each pool is.

One reader for its two callers, so they can never report different numbers: the operator's
`GET /debug/threads`, and the slow-request watch (`web/diagnostics/stall_watch.py`), which takes
the same reading from its own thread while a request is still stalled.
"""

from __future__ import annotations

import sys
import threading
import traceback
from typing import Any

import anyio.to_thread

from rsched.web.live.ioload import pool_stats

FRAMES_PER_THREAD = 12


def _thread_stacks() -> list[dict]:
    """Every live thread by name, with its innermost `FRAMES_PER_THREAD` frames as
    `file:line function`, innermost LAST, the way a traceback reads.
    """
    names = {t.ident: (t.name, t.daemon) for t in threading.enumerate()}
    out = []
    for ident, frame in sys._current_frames().items():   # sanctioned: a live stack sample
        name, daemon = names.get(ident, ("?", False))
        frames = traceback.extract_stack(frame)[-FRAMES_PER_THREAD:]
        out.append({"ident": ident, "name": name, "daemon": daemon,
                    "frames": [f"{fr.filename}:{fr.lineno} {fr.name}" for fr in frames]})
    return sorted(out, key=lambda t: t["name"])


def capture_limiter(state: Any) -> anyio.CapacityLimiter:
    """Keep the anyio worker-thread limiter on the app's `state` and return it.

    Must run on the event loop: anyio resolves the limiter from the running async context, while
    the reading that matters is taken off the loop because the loop is blocked. The object is a
    live counter, readable from any thread once held.
    """
    state.thread_limiter = anyio.to_thread.current_default_thread_limiter()
    return state.thread_limiter


def _limiter_stats(state: Any) -> dict:
    """How many of the threads that serve SYNC handlers are borrowed."""
    try:
        limiter = getattr(state, "thread_limiter", None) or capture_limiter(state)
        return {"total_tokens": limiter.total_tokens, "borrowed_tokens": limiter.borrowed_tokens}
    except Exception as exc:   # a diagnostic never fails the diagnostic
        return {"error": f"{type(exc).__name__}: {exc}"}


def thread_report(state: Any) -> dict:
    """The stacks, plus the numbers that tell "slow" from "queued".

    BOTH pools, because neither alone shows which is saturated: `threadpool` is anyio's, which
    runs sync handlers, and `io_pool` the loop's default executor, which runs every
    `asyncio.to_thread`. A non-zero `io_pool.queued` with `streams.live` at its ceiling is the
    live tails holding the pool. `state` is read with `getattr` because the watch reaches this
    from the request path, where a test app carries only part of it.
    """
    gate = getattr(state, "stream_gate", None)
    return {"in_flight": int(getattr(state, "in_flight", 0)),
            "threadpool": _limiter_stats(state),
            "io_pool": pool_stats(getattr(state, "io_pool", None)),
            "streams": gate.stats() if gate is not None else None,
            "threads": _thread_stacks()}
