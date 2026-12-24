"""Ending a subprocess's PROCESS GROUP the way its members can clean up after.

Every runner that starts its child as the leader of its own group ends a call that outlived
its deadline or its run HERE, one way: SIGTERM to every member, up to `TERM_GRACE_S` for ALL of
them to exit, then SIGKILL for whatever is left. SIGTERM comes first because a process cleans
up only in its handler — git deletes its `index.lock` there and nowhere else. The wait covers
the GROUP, because the member that needs the time is rarely the leader. And the SIGKILL does
not depend on the caller living through the grace: a backstop sends it if the caller dies.
"""

from __future__ import annotations

import contextlib
import logging
import os
import signal
import subprocess
import sys
import time

log = logging.getLogger("rsched.core.procgroup")

#: How long a process group gets between SIGTERM and SIGKILL. Sized to the disk, not to a
#: program: a member blocked in stalled I/O runs its handler only once the I/O returns, and a
#: stalled SCSI command is aborted at 30 s. The wait ends the moment the group is empty, so
#: only a member that ignores SIGTERM costs its caller the whole grace.
TERM_GRACE_S = 30
#: How often the wait looks whether the group has emptied.
_POLL_S = 0.05
#: What the backstop runs: out-sleep the caller's SIGKILL, then send its own. Isolated
#: (`-I -S`), so it reads no environment and imports nothing outside the interpreter.
_BACKSTOP = """\
# rsched procgroup backstop: SIGKILL process group argv[2] after argv[1] seconds
import os, signal, sys, time
time.sleep(float(sys.argv[1]))
try:
    os.killpg(int(sys.argv[2]), signal.SIGKILL)
except ProcessLookupError:
    pass
"""


def terminate(proc: subprocess.Popen[str]) -> bool:
    """End the process group `proc` leads: SIGTERM to every member, up to `TERM_GRACE_S` for
    all of them to exit, SIGKILL for whatever is left. The leader is reaped either way.

    True when the group emptied on SIGTERM alone, so every member ran its own cleanup; False
    when SIGKILL ended it. Signalling the group after its leader is reaped is safe: the kernel
    keeps a group's id reserved while any member lives and answers ESRCH once none does.

    The backstop is armed only while the wait runs. An exception out of the wait leaves it
    armed: a caller interrupted inside the grace is exactly the caller it stands in for.
    """
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGTERM)
    if not _occupied(proc):
        return True
    backstop = _arm(proc.pid)
    deadline = time.monotonic() + TERM_GRACE_S
    while _occupied(proc):
        if time.monotonic() >= deadline:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            _disarm(backstop)
            return False
        time.sleep(_POLL_S)
    _disarm(backstop)
    return True


def _arm(pgid: int) -> subprocess.Popen[bytes] | None:
    """Start the backstop for group `pgid`: an interpreter in a session of its own — so nothing
    that kills the caller reaches it — that SIGKILLs the group one second after the caller
    would have. The kernel hands a group id out again only once the group is empty and the pid
    counter has wrapped, which cannot happen inside that second.

    None when no interpreter could be started: the caller then ends the group alone, which
    holds for as long as the caller lives.
    """
    try:
        return subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", _BACKSTOP, str(TERM_GRACE_S + 1), str(pgid)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
    except (OSError, ValueError) as exc:
        log.warning("no SIGKILL backstop for process group %s: %s", pgid, exc)
        return None


def _disarm(backstop: subprocess.Popen[bytes] | None) -> None:
    """The caller saw the group end: stop its backstop before that one signals anything."""
    if backstop is not None:
        backstop.kill()
        backstop.wait()


def _occupied(proc: subprocess.Popen[str]) -> bool:
    """Whether any member of `proc`'s group is left. The leader is reaped first: until it is,
    its zombie answers for the group. An orphaned member's zombie is reaped by PID 1; without
    a reaping init the wait runs the whole grace.
    """
    proc.poll()
    try:
        os.killpg(proc.pid, 0)
    except ProcessLookupError:
        return False
    return True
