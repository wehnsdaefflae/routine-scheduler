"""One engine subprocess, seen from outside: its command line and environment, its stderr, whether
it is still alive, and how it is stopped.

The child is a fresh interpreter that inherits no configuration, so its command names the config
file and the run homes it must resolve to. An engine leads a session of its own, which is what
makes signalling its process group safe.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import signal
import sys
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core import pidident
from rsched.core.paths import config_file
from rsched.execution import childenv
from rsched.runs.registry import homes_fingerprint

#: How much of an engine's stderr is kept: the tail, which is all anything reads. Keeping every
#: byte would hold them in the daemon for as long as the run lasts.
STDERR_TAIL_BYTES = 256 * 1024

#: How long an aborted engine gets between SIGTERM and SIGKILL: enough for the close-out it
#: writes itself. Deliberately shorter than `procgroup.TERM_GRACE_S`, the grace a command the run
#: was running gets — that group's SIGKILL is left to the backstop `procgroup.terminate` armed, so
#: an abort landing in a model call, which no signal interrupts, stays a short wait.
KILL_GRACE_S = 10
#: How often an abort looks whether the engine is gone.
KILL_POLL_S = 0.5
#: The grace loops running with nobody awaiting them, held so the loop cannot collect one.
_grace_tasks: set[asyncio.Task] = set()

_NOTABLE_RE = re.compile(r"\b(?:WARNING|ERROR|CRITICAL)\b|Traceback \(most recent call last\)")


def engine_cmd(server: ServerConfig, target: str, run_ts: str, *,
               resume: bool = False) -> list[str]:
    """The argv for one run's engine. `target` is a routine slug (resolved under routines_home)
    or a directory path.

    `engine-run` requires `--config` and `--homes` and refuses a mismatch. A config that was
    never loaded from a file is refused here, before a process exists: the child would fall back
    to the default path and run the routine against the production instance.

    The engine works outside the jail, in a directory its runs may write, so `-P` keeps that
    directory off its import path: a `json.py` a run left there would otherwise run unjailed.
    """
    if server.source is None:
        raise RuntimeError(
            "engine_cmd: this ServerConfig was never loaded from a file (source is None), "
            "so the engine subprocess has nothing to point at and would fall back to "
            f"{config_file()} — the production instance. Load the config with "
            "load_server_config(<path>), or stub the spawn (tests do).")
    cmd = [sys.executable, "-P", "-m", "rsched.cli", "engine-run", target,
           "--run-ts", run_ts, "--config", str(server.source), "--homes", homes_fingerprint(server)]
    if resume:
        cmd.append("--resume")
    return cmd


def engine_env() -> dict[str, str]:
    """The daemon's environment for an engine, without import folders relative to its directory.

    PYTHONSAFEPATH stays out: a routine's own scripts would inherit it, and they import the
    modules beside them.
    """
    return childenv.with_absolute_imports(dict(os.environ))


async def wait_keeping_stderr_tail(proc: asyncio.subprocess.Process) -> bytes:
    """Read the engine's stderr to EOF, reap the process, and return the last STDERR_TAIL_BYTES.
    Cancelled, it stops reading as `communicate()` would, so a caller's kill-and-reap drains
    what is left.
    """
    tail = bytearray()
    if proc.stderr is not None:
        while chunk := await proc.stderr.read(64 * 1024):
            tail += chunk
            if len(tail) > STDERR_TAIL_BYTES:
                del tail[:len(tail) - STDERR_TAIL_BYTES]
    await proc.wait()
    return bytes(tail)


def notable_stderr(stderr: bytes, *, max_lines: int = 12, max_chars: int = 800) -> str:
    """The last WARNING/ERROR/CRITICAL/traceback lines of a captured stderr on one line, or "".
    Bounded, so a chatty run cannot flood the daemon log.
    """
    hits = [ln.strip() for ln in stderr.decode("utf-8", "replace").splitlines()
            if _NOTABLE_RE.search(ln)]
    return " | ".join(hits[-max_lines:])[-max_chars:] if hits else ""


def pid_alive(pid: int | None) -> bool:
    """Is `pid` a live PROCESS — what a run's recorded pid can be?

    kill(pid, 0) answers for a thread id too, and the kernel reuses ids, so a stale pid now held
    by one of the daemon's own threads would read as a live engine forever. A thread's /proc
    entry names the process it belongs to (`Tgid`), which tells the two apart; without procfs
    the kill is all there is.
    """
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True   # exists, owned by another uid
    try:
        status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    except OSError:
        return True
    tgid = re.search(r"^Tgid:\s*(\d+)", status, re.MULTILINE)
    return tgid is None or int(tgid[1]) == pid


async def abort_process(pid: int | None, started: float | None = None, *,
                        await_grace: bool = True) -> bool:
    """SIGTERM the engine's process group, then SIGKILL it once the grace period is over; False
    when `pid` is not a run's engine to signal.

    The pid may come from a status.json and outlive its process. `started` is the start time
    recorded beside it: an id since handed to another process is refused, and without a stamp
    liveness alone decides. A pid in the CALLER's own group is never an engine, and signalling
    that group would stop the daemon.

    The group is the engine alone: every command it starts leads a group of its own, which the
    engine ends when the SIGTERM raises its abort flag. Closing the run out is the caller's job.

    The answer is settled by the SIGTERM: everything after it ends the same process whether or
    not anyone waits. `await_grace=False` returns at that point and leaves the grace and its
    SIGKILL to run on their own, for a caller a person is waiting on — a run is interrupted at
    its next turn boundary, so one inside a long action spends the whole grace.
    """
    if not pid or not pid_alive(pid):
        return False
    if pidident.is_same_process(pid, started) is False:
        return False
    try:
        pgid = os.getpgid(pid)
        if pgid == os.getpgrp():
            return False
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return False
    if await_grace:
        await _kill_after_grace(pid)
        return True
    task = asyncio.create_task(_kill_after_grace(pid))
    _grace_tasks.add(task)                      # a task nobody holds may be collected mid-grace
    task.add_done_callback(_grace_tasks.discard)
    return True


async def _kill_after_grace(pid: int) -> None:
    """Wait out the grace the SIGTERM opened, then SIGKILL the group if it is still there."""
    for _ in range(int(KILL_GRACE_S / KILL_POLL_S)):
        await asyncio.sleep(KILL_POLL_S)
        if not pid_alive(pid):
            return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(os.getpgid(pid), signal.SIGKILL)


async def kill_and_reap(proc: asyncio.subprocess.Process) -> None:
    """SIGKILL the session `proc` leads, even if the leader already exited, and reap the leader."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)
    await proc.communicate()
