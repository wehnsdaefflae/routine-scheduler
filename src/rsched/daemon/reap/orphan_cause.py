"""Why an orphan's process tree is gone, where no shutdown mark says so.

The container's pid 1 answers it: an init YOUNGER than the run's last sign of life means the whole
container was recreated under the run, an OLDER one that the daemon alone died inside a living
container — two different investigations. WHAT recreated a container is outside this namespace
(the replacement's memory counters start at zero), so the sentence says where to look and claims
no more. A mark states intent and always outranks this inference.
"""

from __future__ import annotations

from datetime import datetime

from rsched.core.pidident import started_at
from rsched.core.stamps import instant
from rsched.runs.registry import RunInfo

#: The sentence for a boot that found no deliberate-shutdown mark.
UNRECORDED = "cause unrecorded (no deliberate-shutdown mark)"


def pid1_started() -> datetime | None:
    """When pid 1, this container's init, started; None where /proc cannot answer."""
    started = started_at(1)
    return None if started is None else datetime.fromtimestamp(started).astimezone()


def refine(run: RunInfo, cause: str | None, why: str) -> tuple[str, str]:
    """One orphan's `(cause, sentence)`, given what the shutdown mark said.

    Only `unknown` is refined, and only on a measurement. Asked per orphan, not once per boot:
    each run has its own last sign of life, and pid 1 may be older than one and younger than
    another.
    """
    if cause and cause != "unknown":
        return cause, why
    return infer(instant(run.updated)) or ("unknown", why)


def infer(last_sign_of_life: datetime | None) -> tuple[str, str] | None:
    """`container_recreated` or `daemon_died`, with the sentence a person reads in the run's
    closing line — both timestamps in it, so the verdict can be checked. None when either moment
    is unknown: an inference resting on nothing is worse than an honest `unknown`.
    """
    started = pid1_started()
    if last_sign_of_life is None or started is None:
        return None
    init = started.isoformat(timespec="seconds")
    last = last_sign_of_life.isoformat(timespec="seconds")
    if started <= last_sign_of_life:
        return "daemon_died", (
            f"the container was NOT recreated — its init has run since {init}, before this run's "
            f"last sign of life at {last}, so the daemon died inside a living container")
    delta = (started - last_sign_of_life).total_seconds()
    return "container_recreated", (
        f"the CONTAINER was recreated under this run: its init (pid 1) started at {init}, "
        f"{delta:.0f}s AFTER this run's last sign of life at {last}. The run could not have "
        "survived it and wrote no shutdown mark because nothing in this process tree performed "
        "the stop. WHAT recreated the container is outside this namespace — most often the "
        "kernel's OOM killer taking the daemon in this container's own memory cgroup (on the "
        "host: journalctl -k | grep 'Memory cgroup out of memory'), otherwise a deploy or a "
        "manual restart — and only the host can say which")
