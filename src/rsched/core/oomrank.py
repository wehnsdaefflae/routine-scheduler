"""Which process the kernel's OOM killer takes first: a RUN, never the daemon.

Every engine process raises its own `oom_score_adj` to the maximum the moment it starts, and
everything it spawns inherits the value; the daemon keeps 0. When a memory cgroup runs out the
kernel kills its highest-scoring process, so it takes the largest process of SOME run — one
run lost, which the reap resumes or reports — and leaves the daemon, whose death would orphan
every run. Raising needs no privilege, lowering the daemon's would; and a jailed process
cannot write `/proc`, which is why the engine does it once for its whole tree.
"""
from __future__ import annotations

from pathlib import Path

#: The kernel's maximum: a process at 1000 outranks any process at 0 whatever their sizes, so
#: the order between a run and the daemon never depends on how much either holds at the time.
RUN_OOM_SCORE_ADJ = 1000
_SELF = Path("/proc/self/oom_score_adj")


def mark_run_expendable(path: Path = _SELF) -> str:
    """Raise this process's OOM score to the maximum. Returns "" or what went wrong, for the
    caller to log: a run that cannot rank itself still runs, only as likely a victim as the
    daemon.
    """
    try:
        path.write_text(f"{RUN_OOM_SCORE_ADJ}\n", encoding="ascii")
    except OSError as exc:
        return (f"could not raise this run's OOM score ({path}: {exc}); under memory "
                f"pressure the kernel may take the daemon instead of this run")
    return ""
