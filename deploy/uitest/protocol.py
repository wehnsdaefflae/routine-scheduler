"""The spool the browser-test container's two halves speak: `runner.py` serves it, `submit.py` fills
it. A spool and not a socket, because the gate runs in the engine container, which must not hold a
Docker socket. It grants nothing: it lives in the checkout, so whoever can submit a job can already
edit the code the daemon imports. deploy/DOCKER.md, "The browser test container", says why there is
such a container at all.
"""
# A job is a directory, `<spool>/<id>/`:
#   job.json     {"argv", "cwd", "env"}. The WHOLE directory appears by one rename, so the runner
#                never reads half a job.
#   log          stdout and stderr, written as the job runs.
#   claimed      the runner has started it (its pid inside).
#   cancel       the caller wants it ended: SIGTERM to its group, SIGKILL after the grace.
#   result.json  what the runner measured about it (`job_result`), complete before `exit` exists.
#   exit         the exit code, written LAST and atomically: its existence means "finished".
from __future__ import annotations

import json
import os
import time
from pathlib import Path

#: Overrides the spool's default home, `.uitest-jobs` in the checkout these files live in. Both
#: halves mount the checkout at one path, so the default agrees on both sides.
SPOOL_ENV = "UITEST_SPOOL"
#: Touched by the runner every HEARTBEAT_EVERY_S, idle or busy: its age tells a caller "still
#: working" from "there is no runner", which a job nobody picks up cannot.
HEARTBEAT = ".runner-alive"
HEARTBEAT_EVERY_S = 2.0
STALE_AFTER_S = 30.0
#: Exit code for "no runner answered": the number the release gate reads as `unavailable`, a stage
#: that says nothing about the candidate.
NO_RUNNER = 77
#: Exit code for "the runner went away while the job ran" (the `uitest` container restarted).
LOST = 125
#: Seconds between SIGTERM and SIGKILL when a job is cancelled or the runner stops.
TERM_GRACE_S = 10.0

#: What a job's environment may carry across. An ALLOW-list, because the caller's environment holds
#: injected secrets and job.json is a file on disk.
ENV_NAMES = frozenset({"PYTHONPATH", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE",
                       "PYTHONFAULTHANDLER", "LANG", "LC_ALL", "TZ"})
ENV_PREFIXES = ("PYTEST_", "AUDIT_GATE_", "RSCHED_TEST_", "RSCHED_SKIP_", "RSCHED_RETRY_",
                "RSCHED_UI_")

#: What the runner measured about a job, beside its log and its exit code.
RESULT = "result.json"
#: Its one key: the peak of the container's memory cgroup while the job ran (cgroupmem.py).
MEMORY = "memory"
#: `submit.py` prints the reading as this prefix and its JSON on one line of its stdout, which the
#: release gate reads back from the stage's log.
MEMORY_LINE = "uitest memory: "


def spool() -> Path:
    return Path(os.environ.get(SPOOL_ENV) or Path(__file__).resolve().parents[2] / ".uitest-jobs")


def carried_env(env: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in env.items() if k in ENV_NAMES or k.startswith(ENV_PREFIXES)}


def heartbeat_age(root: Path) -> float | None:
    """Seconds since the runner last said it was alive, or None when it never has."""
    try:
        return time.time() - (root / HEARTBEAT).stat().st_mtime
    except OSError:
        return None


def write_result(job: Path, result: dict[str, object]) -> None:
    """Write what the runner measured, leaving out what it could not. Never fatal: a job's outcome
    does not depend on whether anything could be measured about it.
    """
    try:
        kept = {k: v for k, v in result.items() if v is not None}
        if kept:
            write_atomic(job / RESULT, json.dumps(kept))
    except (OSError, TypeError, ValueError):
        pass


def job_result(job: Path) -> dict[str, object]:
    """What the runner measured about this job — `{}` when it measured nothing.

    An absent key means NOT MEASURED and never zero, and an unknown one is carried through: a
    long-running runner and its caller may be from different versions of the checkout.
    """
    try:
        loaded = json.loads((job / RESULT).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
