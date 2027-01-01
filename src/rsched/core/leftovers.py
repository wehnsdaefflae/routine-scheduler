"""LEFTOVER PROCESSES: what a run's commands started and did not end — found, and ended.

A command can leave a process running by giving it a session of its own (the server a util keeps
for later calls, a shell's `nohup`), where no signal aimed at the command's group reaches it. Two
ways still find it. LINEAGE: under a child subreaper every orphan of a run is re-parented to that
one process, so its descendants ARE the run's processes, whatever session they chose
(`runguard`). The MARK: `RUN_MARK` in the environment of every jailed command, inherited by what
it starts, for the search after an engine that took its guard down with it.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

import psutil

#: The environment variable that names the run a process belongs to (`run_mark`).
RUN_MARK = "RSCHED_RUN"
#: How long a leftover gets to end on SIGTERM before SIGKILL.
GRACE_S = 5.0
#: How long a SIGKILLed process gets to disappear.
_KILL_WAIT_S = 2.0
_POLL_S = 0.05
#: How often the search is repeated: a process that ends hands its children on, and only then
#: does a search by lineage see them.
_ROUNDS = 5
_COMMAND_CHARS = 200


@dataclass(frozen=True)
class Leftover:
    """One process that was ended: its id, what it ran, and whether it took SIGKILL."""

    pid: int
    command: str
    killed: bool


def run_mark(target: str, run_ts: str) -> str:
    """The value `RUN_MARK` carries for one run. `target` and `run_ts` are the two arguments the
    spawner hands the engine, verbatim, so both sides spell the same run the same way.
    """
    return f"{target}@{run_ts}"


def descendants(root: int) -> list[psutil.Process]:
    """Every process below `root`, at any depth."""
    try:
        return psutil.Process(root).children(recursive=True)
    except psutil.Error:
        return []


def marked(mark: str) -> list[psutil.Process]:
    """Every process whose environment carries `RUN_MARK` with this value. A process whose
    environment cannot be read — another user's, one that just exited — is not this run's to end.
    """
    found = []
    for proc in psutil.process_iter():
        try:
            if proc.environ().get(RUN_MARK) == mark:
                found.append(proc)
        except (psutil.Error, OSError):
            continue
    return found


def end(find: Callable[[], list[psutil.Process]], *, grace_s: float = GRACE_S) -> list[Leftover]:
    """End every running process `find` returns — SIGTERM, `grace_s` to exit, then SIGKILL — and
    ask again until it returns none. Each is signalled through its psutil handle, which refuses
    an id the kernel has handed to another process since it was found.
    """
    ended: dict[int, Leftover] = {}
    for _ in range(_ROUNDS):
        running = [proc for proc in find() if _running(proc)]
        if not running:
            break
        commands = {proc.pid: _command(proc) for proc in running}
        for proc in running:
            _signal(proc.terminate)
        stubborn = _still_running(running, grace_s)
        for proc in stubborn:
            _signal(proc.kill)
        _still_running(stubborn, _KILL_WAIT_S)
        killed = {proc.pid for proc in stubborn}
        ended.update({pid: Leftover(pid, command, pid in killed)
                      for pid, command in commands.items()})
    return list(ended.values())


def describe(left: list[Leftover]) -> str:
    """One line naming what was ended, for a log."""
    return "; ".join(f"pid {one.pid}{' (SIGKILL)' if one.killed else ''}: {one.command}"
                     for one in left)


def _running(proc: psutil.Process) -> bool:
    """Whether `proc` still runs. A zombie has ended: it is reaped here when it is this
    process's own child, and is its parent's to reap otherwise.
    """
    try:
        if proc.status() != psutil.STATUS_ZOMBIE:
            return proc.is_running()
        proc.wait(timeout=0)
    except psutil.Error:
        pass
    return False


def _still_running(procs: list[psutil.Process], timeout: float) -> list[psutil.Process]:
    """Those of `procs` that still run once `timeout` has passed, or sooner when none does."""
    deadline = time.monotonic() + timeout
    left = procs
    while True:
        left = [proc for proc in left if _running(proc)]
        if not left or time.monotonic() >= deadline:
            return left
        time.sleep(_POLL_S)


def _command(proc: psutil.Process) -> str:
    try:
        return (" ".join(proc.cmdline()) or proc.name())[:_COMMAND_CHARS]
    except psutil.Error:
        return "(unreadable)"


def _signal(send: Callable[[], None]) -> None:
    """Send one signal; a process that is gone, or is no longer the one found, gets none."""
    try:
        send()
    except psutil.Error:
        pass
