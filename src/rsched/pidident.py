"""Is this pid still the PROCESS we recorded — or one the kernel handed out since?

D257's first increment, the operator's own ordering: `psutil` was provisioned into
`pyproject.toml` and `uv.lock` first and deliberately left unimported until the images carried
it, because the abort path is reached by `web/api_run_control.py` and the daemon's runner, and
an importer landing ahead of an image refresh would have broken the daemon's imports on a hot
path. The image now carries it.

THE GAP THIS CLOSES. `runner_state._pid_alive` answers "SOME process holds this id", which is
the most `kill(pid, 0)` can say, and a recorded pid outlives its process: a run's
`status.json` keeps the number after the engine is gone, and the kernel reuses ids. Two
failures follow, in opposite directions:

* **A dead run reads as live** — the reap skips it, and a lane chain or a detached delivery
  waits on an engine that no longer exists. That one `_pid_alive` already narrows: a pid handed
  to one of the daemon's own THREADS is caught by its `Tgid`.
* **The abort signals a stranger.** `abort_process` sends SIGTERM and then SIGKILL to the
  pid's whole process GROUP. If the id was reused, that group belongs to something else. The
  one existing guard is that the caller's own group is never signalled — which saves the daemon
  and nothing else.

Identity needs something that does NOT repeat when a pid does, and that is the process's own
start time. The kernel keeps it (field 22 of `/proc/<pid>/stat`, in clock ticks since boot),
`psutil.Process.create_time()` reads it portably as a float, and nothing can forge it: a new
process with a recycled id has a start time of its own, necessarily LATER than the one we
recorded.

WHY A BARE EQUALITY IS NOT THE PREDICATE. `create_time()` is derived from a tick count and a
boot instant, and the boot instant itself is re-read; the same process can therefore report
values a few milliseconds apart across reads, and across a daemon restart the drift is larger.
So this compares within a TOLERANCE, and treats anything beyond it as "not the same process".
The asymmetry is deliberate and is the whole safety argument: a recorded stamp we cannot
confirm makes the pid NOT ours, which costs a reap (the run is left alone, and the stamp-less
path still has `_pid_alive`), while the converse would cost a SIGKILL sent to a stranger.

WHAT A MISSING STAMP MEANS. A run recorded before this shipped — or any status.json a user
hand-wrote — has no `pid_started`. Those keep exactly the behaviour they had: this module says
`unknown`, and the caller falls back to liveness alone. Nothing is newly refused.
"""

from __future__ import annotations

import os
from pathlib import Path

#: How far two readings of ONE process's start time may differ and still be that process.
#: `create_time()` is a tick count against a re-read boot instant, so a few ms of drift is
#: ordinary; a REUSED pid's start time is later by however long the first process ran, which on
#: any real run is seconds to hours. One second separates the two cases by three orders of
#: magnitude without needing them to agree exactly.
CREATE_TIME_TOLERANCE_S = 1.0


def started_at(pid: int | None) -> float | None:
    """When `pid`'s process started, as a UNIX timestamp — None when it cannot be read.

    `psutil` is the declared dependency for this (D257), and its absence is NOT hedged away:
    the abort path is the one place where "I cannot tell whether that pid is the process I
    think it is" must be answerable rather than guessed, so an environment without it gets
    None — "unknown" — and the caller keeps the liveness-only behaviour instead of acting on a
    half-answer.
    """
    if not pid:
        return None
    try:
        import psutil
    except ImportError:          # pragma: no cover - the lock declares it; see the docstring
        return None
    try:
        return float(psutil.Process(int(pid)).create_time())
    except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError, OverflowError):
        return None


def is_same_process(pid: int | None, recorded_start: float | None) -> bool | None:
    """Is `pid` still the process whose start time is `recorded_start`?

    True — the id and the start time both match, so a signal reaches what we recorded.
    False — the id is held by a DIFFERENT process (reused), or the process is gone.
    None — unanswerable: no stamp was recorded, or this host cannot read one. The caller must
    then fall back to liveness alone, which is what every caller did before this existed.
    """
    if recorded_start is None:
        return None
    live = started_at(pid)
    if live is None:
        # the pid is gone, or unreadable. "Gone" is a definite no; unreadable is only
        # distinguishable by asking whether anything holds the id at all.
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
    """The start time a run's `status.json` recorded beside its pid, or None.

    One reader for the key, so the engine's writer and the daemon's three callers cannot
    disagree about its name or its type (a hand-edited status.json may hold anything).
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


def start_from_proc(pid: int | None) -> float | None:
    """The same answer from `/proc` alone, for comparing against `psutil` in a test.

    Not used in production — `psutil` is the dependency the decision names — but a test that
    only compares psutil with itself cannot tell whether the stamp is the kernel's or an
    artefact of the library, and that is precisely what the reuse guard rests on.
    """
    if not pid:
        return None
    try:
        fields = Path(f"/proc/{int(pid)}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1]
        starttime_ticks = int(fields.split()[19])
    except (OSError, IndexError, ValueError):
        return None
    try:
        hz = os.sysconf("SC_CLK_TCK")
        with Path("/proc/stat").open(encoding="utf-8") as fh:
            btime = next(int(ln.split()[1]) for ln in fh if ln.startswith("btime "))
    except (OSError, ValueError, StopIteration):
        return None
    return btime + starttime_ticks / float(hz)
