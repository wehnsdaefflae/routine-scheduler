"""WHY a run's process is gone: one classifier, read by the daemon's reap and by the engine's
`shell` verdict, so the two can never name the same death differently.

A pure reading of an exit status and a memory sample. Its words are also `abortmark`'s
vocabulary (extended there by `parent_kill`), so a word added here is a word the health stream
gains.
"""

from __future__ import annotations

from pathlib import Path

#: A SIGKILL whose peak resident memory is BELOW this fraction of the host's RAM did not run out
#: of memory, whatever rc=-9 suggests. Generous on purpose: the kernel kills the biggest consumer
#: under pressure, so a true victim sits near the ceiling.
_OOM_PLAUSIBLE_FRACTION = 0.10


def _host_ram_kb() -> int | None:
    """Total host RAM in kB from /proc/meminfo, or None where it cannot be read — and without a
    ceiling to compare against, a peak proves nothing either way.
    """
    try:
        with Path("/proc/meminfo").open(encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return None
    return None


def classify_cause(rc: int | None, *, user_cancel: bool = False,
                   vm_hwm_kb: int | None = None) -> str:
    """Name why a run's process is gone, from its exit status. Each word is a different
    investigation:

      user_abort     — a person asked for it; nothing to diagnose.
      oom_kill       — SIGKILL (rc=-9) with a peak that supports it.
      signal_kill    — died on some other signal, or on SIGKILL with a peak far below the
                       host's RAM: a supervisor stop, a deploy, a manual kill.
      engine_crash   — exited non-zero on its own; the traceback is the lead.
      no_finish      — exited CLEANLY yet wrote no finish, which is an engine defect.
      unknown        — rc was never observed; honest, and filterable.

    The daemon adds one of its own, `stalled`: it ended a run that had stopped moving
    (`daemon/watches/stuck`).

    `vm_hwm_kb` is the dead engine's peak resident memory when one was captured. It only ever
    moves a verdict AWAY from `oom_kill`, and only when it is low enough to contradict it; an
    absent sample leaves the rc=-9 reading as it is.
    """
    if user_cancel:
        return "user_abort"
    if rc is None:
        return "unknown"
    if rc == -9:
        ram = _host_ram_kb()
        if vm_hwm_kb and ram and vm_hwm_kb < ram * _OOM_PLAUSIBLE_FRACTION:
            return "signal_kill"
        return "oom_kill"
    if rc < 0:
        return "signal_kill"
    return "engine_crash" if rc else "no_finish"
