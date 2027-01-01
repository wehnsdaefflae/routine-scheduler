"""The RUN GUARD: a process above the engine that ends what the run leaves behind.

`stand_guard` splits the calling process in two. The child goes on as the engine. The parent is
the child subreaper: every process the run's commands orphan is re-parented to it, whatever
session or group that process chose. It waits for the engine and then ends every process still
below it (`leftovers.end`). It holds no run state and does no work, so it outlives an engine that
crashes or is killed, and cleans up after that one too.

It reaps each orphan as it exits. Left unreaped, a zombie counts as a live member of its process
group, and `procgroup.terminate` would wait out its whole grace on it.
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import os
import signal

from rsched.core import leftovers

log = logging.getLogger("rsched.core.runguard")

_PR_SET_CHILD_SUBREAPER = 36
#: Held back across the split, so that none arrives in the guard before it ignores them.
_HELD = frozenset({signal.SIGTERM})
_SIGNAL_EXIT_BASE = 128


def stand_guard() -> int | None:
    """None in the process that goes on as the engine. In the guard: the engine's exit code,
    returned once the engine is gone and nothing it started is left — or the engine's death by
    signal, repeated, so the spawner reads the ending it would have read without a guard.

    Where no guard can be had (no subreaper on this kernel, no second process) the caller is the
    engine, unguarded, and the reason is logged.
    """
    if problem := _adopt_orphans(on=True):
        log.warning("no run guard — a process this run leaves behind is not ended here: %s",
                    problem)
        return None
    signal.pthread_sigmask(signal.SIG_BLOCK, _HELD)
    try:
        engine = os.fork()
    except OSError as exc:
        _adopt_orphans(on=False)   # an engine that adopted orphans would have to reap them
        signal.pthread_sigmask(signal.SIG_UNBLOCK, _HELD)
        log.warning("no run guard — a process this run leaves behind is not ended here: %s",
                    exc)
        return None
    if engine == 0:   # a subreaper's child is not one itself, so the engine adopts nothing
        signal.pthread_sigmask(signal.SIG_UNBLOCK, _HELD)
        return None
    # The spawner's SIGTERM asks the ENGINE to stop, and the guard has to see that through.
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, _HELD)
    status = _await(engine)
    if left := leftovers.end(lambda: leftovers.descendants(os.getpid())):
        log.warning("the run left %d process(es) running and they were ended: %s",
                    len(left), leftovers.describe(left))
    if os.WIFSIGNALED(status):
        return _die_by(os.WTERMSIG(status))
    return os.waitstatus_to_exitcode(status)


def _adopt_orphans(*, on: bool) -> str:
    """Make this process the child subreaper, or stop being it; the problem, or "" for none."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(_PR_SET_CHILD_SUBREAPER, int(on), 0, 0, 0) != 0:
            return f"prctl(PR_SET_CHILD_SUBREAPER): {os.strerror(ctypes.get_errno())}"
    except (OSError, AttributeError) as exc:
        return f"prctl is not available: {exc}"
    return ""


def _await(engine: int) -> int:
    """The engine's wait status. Every other child that exits meanwhile is an adopted orphan,
    reaped here.
    """
    while True:
        try:
            pid, status = os.waitpid(-1, 0)
        except ChildProcessError:   # no child left and the engine never seen: it is gone
            return 0
        if pid == engine:
            return status


def _die_by(sig: int) -> int:
    """End this process by `sig`, as the engine ended. The conventional exit code comes back
    only where the signal could not be delivered.
    """
    with contextlib.suppress(OSError, ValueError):
        signal.signal(sig, signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {sig})
    with contextlib.suppress(OSError):
        os.kill(os.getpid(), sig)
    return _SIGNAL_EXIT_BASE + sig
