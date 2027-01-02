"""How a util, script or shell call ENDED when it did not simply exit: stopped by a signal, or
stopped on purpose by the run's abort, a person's cancel or the disk floor.

A deadline, an abort, a cancel, a full disk and a kernel kill call for different next moves, so
the observation names which one happened. A negative exit code means a SIGNAL and nothing else: the
deadline exits `process.TIMEOUT_EXIT`, a positive code, for all three kinds.
"""

from __future__ import annotations

import resource
import signal

from rsched.core import diskfloor, scratch
from rsched.engine.loop.run_context import RunContext
from rsched.execution import process
from rsched.health import log as health_log
from rsched.runs import deathcause


def note_if_killed(ctx: RunContext, kind: str, name: str, code: int) -> dict:
    """The observation fields for a child command the KERNEL stopped — `{}` for an ordinary
    exit — filing a `util_killed` health event on the way.

    One measurement reaches both the health stream and the run: a bare `exit: -9` reads like an
    ordinary crash and gets retried, while "killed by SIGKILL, the cgroup OOM killer" gets the
    work chunked instead. The verdict is the classifier the daemon applies to a dying engine,
    deliberately not a second one. `children_vm_hwm_kb` is this run's high-water mark across
    ALL its finished children — an upper bound on the one that died.
    """
    if code >= 0:
        return {}
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss or None
    health_log.log_health_event(
        ctx.server.routines_home, "util_killed",
        routine=ctx.routine.slug, run_id=ctx.run_id,
        detail=f"{kind} {name} was killed by signal {-code} (run turn {ctx.turn})",
        kind=kind, util=name, signal=-code,
        children_vm_hwm_kb=peak)
    try:
        signame = signal.Signals(-code).name
    except ValueError:            # a signal number this platform does not name
        signame = f"signal {-code}"
    cause = deathcause.classify_cause(code, vm_hwm_kb=peak)
    fields: dict = {"killed_by": signame, "signal": -code, "kill_cause": cause}
    if cause == "oom_kill":
        # The peak rides the observation ONLY where it supports the verdict: on a
        # `signal_kill` it says nothing about the death.
        fields["children_vm_hwm_kb"] = peak
    return fields


def _ended_by_abort(ctx: RunContext, code: int) -> bool:
    """Whether the run's abort ended this call. A command that exited `ABORT_EXIT` by itself
    just as its run was aborted counts as ended by the abort — it would have been, a moment
    later.
    """
    return code == process.ABORT_EXIT and ctx.aborted()


def _ended_by_cancel(code: int) -> bool:
    """Whether a PERSON stopped this call. `CANCEL_EXIT` is reported by `run_jailed` only when
    its own `cancelled` callback said so, so the code alone is the evidence.
    """
    return code == process.CANCEL_EXIT


def ended_by_a_person(ctx: RunContext, code: int) -> str | None:
    """Which DELIBERATE ending this call had, as the observation field that names it — or None.
    A call a person ended is not a failure: no reliability tick, no `usage`, no repair route.
    """
    if _ended_by_abort(ctx, code):
        return "aborted"
    if _ended_by_cancel(code):
        return "cancelled"
    return None


def ended_by_the_floor(ctx: RunContext, kind: str, name: str, code: int) -> str | None:
    """The observation field for a call THE DISK FLOOR ended (`core/diskfloor.py`), or None —
    filing a `disk_floor` health event on the way, since a disk that needs room made is the
    operator's to know. Not the command's failure either: no reliability tick, no `usage`, no
    repair route. `DISK_EXIT` is reported by `run_jailed` only for that ending, so the code
    alone is the evidence.
    """
    if code != process.DISK_EXIT:
        return None
    made = scratch.current()
    now = diskfloor.measured(made) if made is not None else None
    health_log.log_health_event(
        ctx.server.routines_home, "disk_floor",
        routine=ctx.routine.slug, run_id=ctx.run_id,
        detail=f"{kind} {name} was ended at the disk floor (run turn {ctx.turn}): "
               f"{now.said if now is not None else 'the disk could not be measured afterwards'}",
        kind=kind, util=name)
    return "disk_floor"
