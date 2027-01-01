"""Finding and ending the processes a run left running (`core/leftovers.py`)."""

from __future__ import annotations

import os
import signal
import subprocess
import time
import uuid
from pathlib import Path

from helpers import pid_alive
from rsched.core import leftovers


def _until(check, limit: float = 10.0) -> None:
    deadline = time.monotonic() + limit
    while not check():
        assert time.monotonic() < deadline, "the child never got ready"
        time.sleep(0.02)


def _detached(cmd: list[str], mark: str | None = None) -> subprocess.Popen[bytes]:
    """A process in a session of its own, as a util leaves one, carrying `mark` or none."""
    env = {**os.environ, **({leftovers.RUN_MARK: mark} if mark else {})}
    return subprocess.Popen(cmd, env=env, start_new_session=True)


def test_a_marked_process_is_ended_and_an_unmarked_one_is_left_alone():
    """The mark's VALUE is the whole selection: the processes beside it, in the same kind of
    session, belong to nobody or to another run.
    """
    routine = f"/routines/{uuid.uuid4().hex}"
    mark = leftovers.run_mark(routine, "20260101-000000")
    ours, unmarked = _detached(["sleep", "300"], mark), _detached(["sleep", "300"])
    another = _detached(["sleep", "300"], leftovers.run_mark(routine, "20260101-010000"))
    try:
        left = leftovers.end(lambda: leftovers.marked(mark))
        ours.wait(timeout=5)
        assert [(one.pid, one.killed) for one in left] == [(ours.pid, False)]
        assert "sleep 300" in leftovers.describe(left)
        assert pid_alive(unmarked.pid)
        assert pid_alive(another.pid)
    finally:
        for proc in (ours, unmarked, another):
            proc.kill()
            proc.wait()


def test_a_process_that_ignores_sigterm_is_killed_after_the_grace(tmp_path: Path):
    """The grace is an offer, not a condition: what is still there afterwards takes SIGKILL, and
    the record says so.
    """
    mark = leftovers.run_mark(f"/routines/{uuid.uuid4().hex}", "20260101-000000")
    ready = tmp_path / "ready"
    deaf = _detached(["bash", "-c", f"trap '' TERM; touch {ready}; while :; do sleep 0.05; done"],
                     mark)
    try:
        _until(ready.exists)
        left = leftovers.end(lambda: leftovers.marked(mark), grace_s=0.3)
        deaf.wait(timeout=5)
        assert any(one.pid == deaf.pid and one.killed for one in left)
        assert leftovers.marked(mark) == []
    finally:
        deaf.kill()
        deaf.wait()


def test_a_grandchild_that_left_the_group_is_still_a_descendant(tmp_path: Path):
    """Lineage does not care which session a process chose, which is what the group signal
    cannot say, nor how far below the root it is: a util's server is a child of the util.
    """
    pidfile = tmp_path / "pid"
    root = subprocess.Popen(
        ["bash", "-c", f"bash -c 'setsid sleep 300 & echo $! > {pidfile}; wait' & wait"],
        start_new_session=True)
    sleeper = 0
    try:
        _until(lambda: pidfile.exists() and pidfile.read_text(encoding="utf-8").strip() != "")
        sleeper = int(pidfile.read_text(encoding="utf-8"))
        assert os.getpgid(sleeper) != os.getpgid(root.pid)
        assert sleeper in [proc.pid for proc in leftovers.descendants(root.pid)]
        left = leftovers.end(lambda: leftovers.descendants(root.pid))
        _until(lambda: not pid_alive(sleeper))
        assert sleeper in [one.pid for one in left]
    finally:
        root.kill()
        root.wait()
        if sleeper and pid_alive(sleeper):
            os.kill(sleeper, signal.SIGKILL)


def test_nothing_to_end_is_an_empty_answer_at_once():
    started = time.monotonic()
    assert leftovers.end(lambda: leftovers.marked(f"nobody@{uuid.uuid4().hex}")) == []
    assert leftovers.descendants(2 ** 22 + 1) == []      # an id no process holds
    assert time.monotonic() - started < leftovers.GRACE_S
