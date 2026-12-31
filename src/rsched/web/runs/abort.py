"""Stopping a run's process: the one sequence behind every stop control in the console."""

from __future__ import annotations

from pathlib import Path

from rsched.core import pidident
from rsched.daemon import active_runs
from rsched.daemon.engine_process import abort_process
from rsched.daemon.runner import Runner
from rsched.runs import abortmark
from rsched.runs.registry import TERMINAL_STATES

from .lookup import owner_dir, read_status


async def abort_with_fallback(runner: Runner, run_id: str, run_dir: Path,
                              reason: str = "cancelled from the console") -> bool:
    """Stop a run; False when there was no live process to stop. The runner stops the runs it
    owns, and the recorded pid reaches any other (a CLI run, one from before a restart).

    `reason` names the control that was used. It is written down before the signal, which
    carries no sender. A run its status calls ended is never signalled: the pid it last had may
    belong to any process now, and for a live one the recorded start time refuses a reused pid.

    Every caller here is a click, so none of them waits out the kill grace: the record is
    written and the signal sent before this answers, and the SIGKILL that ends the grace runs
    without the browser holding its request open for it.
    """
    status = read_status(run_dir)
    if status.get("state") in TERMINAL_STATES:
        return False
    pid = status.get("pid")
    abortmark.write(run_dir, actor="user", reason=reason, pid=pid)
    if await runner.abort(run_id, active_runs.home_of(runner.server, owner_dir(run_dir)),
                          await_grace=False):
        return True
    return await abort_process(pid, pidident.recorded_start(status), await_grace=False)
