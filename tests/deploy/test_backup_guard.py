"""No time limit ends a backup run; its own guard does (`deploy/backup/guard.sh`). The steps that
are no copy get `WEDGE_S` seconds together, a copy's time is never counted, and while the run
lives the guard stamps the heartbeat the backup watch reads."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest

from backup_builders import LOCAL_SSH, REAL_RSYNC, run_backup, share_root
from deploy_state_builders import instance_home
from helpers import write_executable

DAY = "2026-10-01"
#: A guard that looks every second and gives an ended run three seconds to record itself.
QUICK = {"GUARD_TICK_S": "1", "GUARD_GRACE_S": "3"}
WEDGED = "the steps outside a copy took more than 2s in all: a target stopped answering"

#: Stubs that never answer for the step named: the local disk attaching, and the far end's shell.
NEVER_LISTS = f'#!/bin/sh\ncase "$1" in */dev/shm/*) exec sleep 300 ;; esac\nexec {shutil.which("ls")} "$@"\n'
NEVER_PREPARES = LOCAL_SSH.replace('exec "$@"', '[ "$1" = "sh" ] && exec sleep 300\nexec "$@"')
#: A step that cannot be ended with SIGTERM.
IGNORES_TERM = ('#!/bin/sh\ncase "$1" in */dev/shm/*) trap "" TERM; exec sleep 300 ;; esac\n'
                f'exec {shutil.which("ls")} "$@"\n')


@pytest.fixture
def roots(tmp_path) -> Iterator[tuple[Path, Path]]:
    with share_root(tmp_path) as local:
        yield local, local.parent / "offbox" / "rsched-backup"


@pytest.fixture
def night(tmp_path, roots):
    """One night with both tiers on; returns the process, the attempt rows and the seconds it
    took."""
    home = instance_home(tmp_path)
    log = tmp_path / "attempts.jsonl"

    def run(*, stubs: dict[str, str] | None = None, rsync: str | None = None, **overrides: str):
        for name, body in {"ssh": LOCAL_SSH, **(stubs or {})}.items():
            write_executable(home.parent / "bin" / name, body)
        began = time.monotonic()
        proc = run_backup(home, roots[0], DAY, rsync=rsync, overrides={
            "MIRROR_ROOT": str(roots[1]), "BACKUP_ATTEMPTS_FILE": str(log),
            "BACKUP_ALIVE_FILE": str(tmp_path / "alive" / "backup-alive"), **overrides})
        rows = ([json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
                if log.is_file() else [])
        return proc, rows, time.monotonic() - began

    return run


def _lock_is_free(tmp_path: Path) -> bool:
    """Does nothing hold the night's lock any more? Every process under the run inherits it."""
    return subprocess.run(["flock", "-n", str(tmp_path / "backup.lock"), "true"],
                          check=False).returncode == 0


@pytest.mark.parametrize(("stubs", "env", "expected"), [
    ({"ls": NEVER_LISTS}, {}, [("local", "killed")]),
    ({"ssh": NEVER_PREPARES}, {"MIRROR_SSH": "nas-under-test"},
     [("local", "complete"), ("offbox", "killed")]),
], ids=["the local disk attaching", "the far end's shell"])
def test_a_run_wedged_outside_a_copy_is_ended_by_its_own_guard(night, tmp_path, stubs, env,
                                                               expected):
    """Nothing else would end it: the unit has no time limit, and every later night would wait on
    the lock this run holds."""
    proc, rows, took = night(stubs=stubs, WEDGE_S="2", **QUICK, **env)
    assert took < 60, "the run waited on the step that never answers"
    assert proc.returncode != 0, "a wedged night was reported as a success"
    assert [(row["tier"], row["outcome"]) for row in rows] == expected
    assert rows[-1]["note"] == f"SIGTERM — the attempt was cut short, not finished ({WEDGED})"
    assert f"WEDGED — {WEDGED}" in proc.stderr
    assert _lock_is_free(tmp_path), "the step that never answered still holds the lock"


@pytest.mark.slow
def test_the_time_a_copy_takes_is_never_counted(night):
    """A copy has its own limit, whether it still moves; four times the guard's budget inside one
    costs the night nothing."""
    slow = f'#!/bin/sh\ncase "$*" in *--delete-excluded*) sleep 12 ;; esac\nexec {REAL_RSYNC} "$@"\n'
    proc, rows, took = night(rsync=slow, WEDGE_S="8", **QUICK)
    assert took > 12
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert [(row["tier"], row["outcome"]) for row in rows] == [("local", "complete"),
                                                               ("offbox", "complete")]


def test_a_step_that_ignores_the_signal_is_killed_with_the_run(night, tmp_path):
    """The handler cannot run behind a step that will not end, so after the grace the run and
    everything under it are killed: no row, and the lock is free for the next night."""
    proc, rows, took = night(stubs={"ls": IGNORES_TERM}, WEDGE_S="2", **QUICK)
    assert took < 60
    assert proc.returncode == -9
    assert rows == []
    assert _lock_is_free(tmp_path)


def test_a_finished_run_leaves_no_guard_behind(night, tmp_path):
    """A guard that outlived its run would hold the run's streams and its lock until its next look."""
    proc, _rows, took = night(GUARD_TICK_S="60")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert took < 30, "the run's streams stayed open behind it"
    assert _lock_is_free(tmp_path)


def test_a_living_run_stamps_its_heartbeat_where_the_folder_exists(night, tmp_path):
    """The stamp is the moment of the guard's last look. Its folder is never created: under the
    routines home that would plant an empty home for the next night to back up."""
    night()
    assert not (tmp_path / "alive").exists()
    (tmp_path / "alive").mkdir()
    before = datetime.now().astimezone()
    night()
    stamped = datetime.fromisoformat((tmp_path / "alive" / "backup-alive").read_text().strip())
    assert abs((stamped - before).total_seconds()) < 60
