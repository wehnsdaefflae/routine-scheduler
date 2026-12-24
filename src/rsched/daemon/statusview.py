"""What is live right now, and in what STATE — the one reader of an active run's status.json.

Two callers ask the same question and used to answer it privately. The restart machine needs the
STATES, because a run parked on a person defers a self-restart (`daemon/restart.py`, `PARKED`);
`/api/status` needs the same facts as something a reader can act on. Serving only
`host/slug -> run_id` left every consumer of that payload unable to tell a run that is working
from one parked on a question — the console says "a parked run defers the drain" while giving
nobody the data to see it — and the alternative was one request per routine. The two maps are
published side by side rather than as one richer value, because every known consumer reads
`active_runs` for its SIZE alone; a sibling key changes nothing they do.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rsched.core.paths import read_json

if TYPE_CHECKING:
    from collections.abc import Iterable

    from .runner_state import ActiveRun

#: What a live run's state reads as when it has not written a legible status.json yet.
UNKNOWN = "unknown"


def run_state(run: ActiveRun) -> str:
    """The state this run last wrote for itself — the filesystem is the interface, never the
    process, so a run the daemon has only queued answers too.
    """
    st = read_json(run.run_dir / "status.json")
    return str(st.get("state") or UNKNOWN) if isinstance(st, dict) else UNKNOWN


def states(active: Iterable[ActiveRun]) -> list[str]:
    """Current state of each active run — what the restart/drain check reads.

    EVERY active run counts, a detached background task included. The exclusion that used to sit
    here rested on `start_new_session=True` letting the task outlive the daemon's SIGTERM, and no
    deployment honours that: under Docker the daemon's exit ends tini (PID 1) and the kernel
    SIGKILLs the whole PID namespace; under the systemd unit the default KillMode=control-group
    kills every process left in the cgroup. A new session changes the session, not the container
    and not the cgroup. So the task did not survive — it died at rc=-9, the boot reap closed it
    `aborted`/`daemon_restart`, and its owner was handed "[background task was cancelled]": the
    one class of run the drain exists to protect, restarted out from under precisely because it
    was excluded. The wait it costs is bounded by the task's own budget
    (`daemon/background/detached.py`), and a background task can never park on a user, so the gap
    always comes.
    """
    return [run_state(run) for run in active]


def status_fields(active: dict[tuple[str, str], ActiveRun]) -> dict[str, dict[str, str]]:
    """The two keys `/api/status` publishes about live runs: who is active, and in what state.

    Keyed `home/slug` in both, so a reader joins them without parsing anything: the active map is
    keyed by home AND slug (`daemon/active_map.py`), because the three homes are independent
    namespaces and the slug alone names up to three different runs.
    """
    return {"active_runs": {f"{h}/{s}": r.run_id for (h, s), r in active.items()},
            "active_run_states": {f"{h}/{s}": run_state(r) for (h, s), r in active.items()}}
