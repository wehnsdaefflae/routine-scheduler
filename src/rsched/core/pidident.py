"""Is this pid still the PROCESS we recorded — or one the kernel handed out since?

A recorded pid outlives its process and the kernel reuses ids, so "something holds this id"
neither proves a run is alive nor makes it safe to signal. What does not repeat when a pid
does is the process's START TIME: a recycled id belongs to a process that started later.
Two readings of one process drift by milliseconds, so they are compared within a tolerance,
and the doubt falls the safe way — a stamp that cannot be confirmed makes the pid NOT ours,
which costs a reap, where the converse would cost a signal sent to a stranger.
"""

from __future__ import annotations

import os

import psutil

#: How far two readings of ONE process's start time may differ and still be that process.
#: The reading is a tick count against a re-read boot instant, so a few ms of drift is
#: ordinary, while a REUSED pid's start is later by however long the first process ran.
CREATE_TIME_TOLERANCE_S = 1.0


def started_at(pid: int | None) -> float | None:
    """When `pid`'s process started, as a UNIX timestamp — None when the KERNEL would not
    answer (no such process, or no permission to ask). `psutil` is a hard dependency imported
    at module scope, so None never means a missing library.
    """
    if not pid:
        return None
    try:
        return float(psutil.Process(int(pid)).create_time())
    except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError, OverflowError):
        return None


def is_same_process(pid: int | None, recorded_start: float | None) -> bool | None:
    """Is `pid` still the process whose start time is `recorded_start`?

    True — the id and the start time both match, so a signal reaches what was recorded.
    False — the id is held by a DIFFERENT process (reused), or the process is gone.
    None — unanswerable: no stamp was recorded, or this host cannot read one. The caller then
    falls back to liveness alone.
    """
    if recorded_start is None:
        return None
    live = started_at(pid)
    if live is None:
        # Gone is a definite no; unreadable is told apart only by asking whether anything
        # holds the id at all.
        return False if not _holds_id(pid) else None
    return abs(live - float(recorded_start)) <= CREATE_TIME_TOLERANCE_S


def _holds_id(pid: int | None) -> bool:
    """Does ANY process hold this id — `kill(pid, 0)`, with EPERM read as existence."""
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except (PermissionError, ValueError, OverflowError):
        return True
    return True


def recorded_start(status: dict | None) -> float | None:
    """The start time a run's `status.json` recorded beside its pid (`pid_started`), or None.
    The ONE reader of the key: a hand-edited status.json may hold anything.
    """
    if not isinstance(status, dict):
        return None
    try:
        val = status.get("pid_started")
        return float(val) if val is not None else None
    except (TypeError, ValueError):
        return None


def own_start() -> float | None:
    """This process's own start time, for the engine to record beside its pid."""
    return started_at(os.getpid())
