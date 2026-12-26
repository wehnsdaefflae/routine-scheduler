"""The requests in flight, and the thread that samples the process while one of them stalls.

The reading has to be taken while the request is still waiting, and a blocked event loop runs no
callbacks: anything scheduled on it would read a pool that had already drained. So the watcher
is one ordinary OS thread that takes no token from either thread pool it measures. It is started
on demand and retires when nothing is in flight; the cooldown, the finite list of thresholds and
the ring of files bound what it costs a process that is already in trouble.
"""

from __future__ import annotations

import contextlib
import itertools
import logging
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from fastapi import FastAPI

from rsched.core.paths import atomic_write_json
from rsched.web.system import threadreport

from . import stall_snapshot
from .stall_snapshot import InFlight

log = logging.getLogger("rsched.web")

#: A request slower than this is recorded, logged and, while it is still running, sampled. Well
#: above what any console read model costs, so a request over it is queueing or contention.
SLOW_REQUEST_S = 2.0

#: The later thresholds a request still in flight is read again at: one reading at the floor
#: says nothing about the rest of a long wait.
ESCALATE_S = (8.0, 32.0)

#: Least time between two first readings. A stall is shared, so many requests cross the floor at
#: once with the same answer, and one snapshot serves them all.
SAMPLE_COOLDOWN_S = 30.0

#: How often the watcher looks: well under `SLOW_REQUEST_S`, so a request is caught in flight.
TICK_S = 0.25

#: Quiet ticks before the watcher retires.
IDLE_TICKS = 8


class SlowWatch:
    """The register of requests in flight (`arm` on entry, `disarm` on exit) and its watcher
    thread. One per app, on `app.state.slow_watch`.
    """

    def __init__(self, app: FastAPI, *, cooldown_s: float = SAMPLE_COOLDOWN_S,
                 tick_s: float = TICK_S, keep: int = stall_snapshot.SAMPLE_KEEP,
                 idle_ticks: int = IDLE_TICKS,
                 escalate_s: Sequence[float] = ESCALATE_S,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.app = app
        self.cooldown_s = cooldown_s
        self.tick_s = tick_s
        self.keep = keep
        self.idle_ticks = idle_ticks
        self.escalate_s = tuple(escalate_s)
        self._clock = clock     # what a wait is measured on; the thread's own pause is real time
        self._lock = threading.Lock()
        self._live: dict[int, InFlight] = {}
        self._ids = itertools.count(1)
        self._samples = itertools.count(1)   # two snapshots inside one second need two names
        #: When the last first reading was taken. None yet is -inf, never 0.0: on a freshly
        #: booted host a zero would read as a cooldown in progress.
        self._last = float("-inf")
        self._thread: threading.Thread | None = None

    # ---- the request path -----------------------------------------------------------------

    def arm(self, method: str, path: str) -> int:
        """Register a request as in flight; returns the token `disarm` takes."""
        with self._lock:
            if self._thread is None:
                # Here, on the event loop: anyio resolves its limiter from the running loop, so
                # the watcher's own thread could not.
                with contextlib.suppress(Exception):   # request path: fail open
                    threadreport.capture_limiter(self.app.state)
                thread = threading.Thread(target=self._watch, name="rsched-slow-watch",
                                          daemon=True)
                thread.start()
                self._thread = thread   # only a thread that started is one to count on
            token = next(self._ids)
            self._live[token] = InFlight(method, path, self._clock())
            return token

    def disarm(self, token: int) -> str:
        """Deregister the request; returns the snapshot taken while it ran, or ""."""
        with self._lock:
            request = self._live.pop(token, None)
            return request.sample if request is not None else ""

    # ---- the watcher ----------------------------------------------------------------------

    def _watch(self) -> None:
        idle = 0
        while not (idle >= self.idle_ticks and self._retired()):
            time.sleep(self.tick_s)
            try:
                idle = 0 if self._tick() else idle + 1
            except Exception:   # a diagnostic never takes the daemon down with it
                log.warning("slow self-sample tick failed", exc_info=True)
                idle += 1

    def _retired(self) -> bool:
        """Give the watch up, unless a request arrived since the last look. Decided under the lock
        `arm` starts a watcher under, so no request ever counts on a thread that is leaving.
        """
        with self._lock:
            if self._live:
                return False
            self._thread = None
            return True

    def _tick(self) -> bool:
        """One look. Returns whether anything was in flight (a quiet tick retires the thread)."""
        now = self._clock()
        thresholds = (self._floor(), *self.escalate_s)
        with self._lock:
            live = list(self._live.values())
            due = {r: step for r in live
                   if (step := stall_snapshot.owed(now - r.started, r.read_at,
                                                   thresholds)) is not None}
            # The cooldown gates first readings only. A follow-up is bounded by the thresholds,
            # and would always fall inside the cooldown its own first reading started.
            follow_up = any(r.sample for r in due)
            if due and (follow_up or now - self._last >= self.cooldown_s):
                self._last = now
            else:
                due = {}
        if due:
            self._take(now, due, live)
        return bool(live)

    def _floor(self) -> float:
        return float(getattr(self.app.state, "slow_request_s", SLOW_REQUEST_S))

    def _take(self, now: float, due: dict[InFlight, float], live: Sequence[InFlight]) -> None:
        """Write one snapshot and point every request in flight at it.

        `due` maps each request that owes a reading to the threshold it owes it at; the one that
        has waited longest is named as the trigger. The requests are pointed at the file before
        it is written, because one finishing in between would lose the name its slow row
        carries; a failed write takes the pointers back.
        """
        home = getattr(getattr(self.app.state, "server", None), "routines_home", None)
        if home is None:
            return
        trigger = min(due, key=lambda r: r.started)
        body = stall_snapshot.body(now, trigger, live, self._floor(), self.app.state,
                                   follows=trigger.sample)
        d = Path(home) / ".control" / stall_snapshot.SAMPLES_DIR
        # zero-padded, because `prune` keeps the newest by sorted name
        name = f"{time.strftime('%Y%m%d-%H%M%S')}-{next(self._samples):03d}.json"
        with self._lock:
            # Every request in the snapshot, not only the due ones, and read at the floor by it:
            # one that crosses the floor a tick later owes no second reading of the same stall.
            pointed = {r: r.read_at for r in live if not r.sample}
            for r in pointed:
                r.sample = name
                r.read_at = max(r.read_at, self._floor())
            for r, step in due.items():
                r.read_at = max(r.read_at, step)
        try:
            atomic_write_json(d / name, body)
        except OSError as exc:
            log.warning("slow self-sample write failed (%s): %s", d / name, exc)
            with self._lock:
                for r, read_at in pointed.items():
                    r.sample = ""
                    if r not in due:   # it was never read, so its first reading is still owed
                        r.read_at = read_at
            return
        stall_snapshot.prune(d, self.keep)
        log.warning("slow self-sample %s: %s %s still in flight after %.1fs",
                    name, trigger.method, trigger.path, now - trigger.started)


# ---- what the middleware calls: before and after every request, so neither ever raises --------

def arm(state, method: str, path: str) -> int | None:
    """Register an in-flight request, or None when this app carries no watch."""
    watch = getattr(state, "slow_watch", None)
    if watch is None:
        return None
    try:
        return int(watch.arm(method, path))
    except Exception:
        log.warning("slow self-sample arm failed", exc_info=True)
        return None


def disarm(state, token: int | None) -> str:
    """The snapshot taken while that request ran, or ""."""
    watch = getattr(state, "slow_watch", None)
    if watch is None or token is None:
        return ""
    try:
        return str(watch.disarm(token))
    except Exception:
        log.warning("slow self-sample disarm failed", exc_info=True)
        return ""
