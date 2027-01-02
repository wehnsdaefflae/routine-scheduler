"""A copy is limited by whether it still moves, never by how long it takes: rsync's own
`--timeout` ends one that moved nothing for `STALL_S`, on both tiers, and the attempt's row says
that it stalled. The unit's time limit is the last resort behind it."""

from __future__ import annotations

import json
import shlex
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from backup_builders import LOCAL_SSH, REAL_RSYNC, run_backup, share_root
from deploy_state_builders import instance_home
from helpers import write_executable

DAY = "2026-10-01"
#: The stall limit the tests run with, in seconds.
STALL = "3"

#: An `ssh` that runs a far-end shell snippet here and never lets the far end of an rsync answer.
SILENT_FAR_END = LOCAL_SSH.replace('exec "$@"', '[ "$1" = "rsync" ] && exec sleep 300\nexec "$@"')

#: What rsync prints when its `--timeout` ends it.
TIMED_OUT = ("echo '[sender] io timeout after 3 seconds -- exiting' >&2; "
             "echo 'rsync error: timeout in data send/receive (code 30)' >&2; exit 30")


@pytest.fixture
def roots(tmp_path) -> Iterator[tuple[Path, Path]]:
    with share_root(tmp_path) as local:
        yield local, local.parent / "offbox" / "rsched-backup"


@pytest.fixture
def night(tmp_path, roots):
    """One night with both tiers on and the stall limit at `STALL`; returns the process, the
    attempt rows and the arguments of every rsync call, in order."""
    home = instance_home(tmp_path)
    log, calls = tmp_path / "attempts.jsonl", tmp_path / "rsync-calls"

    def run(*, fails: str = "", ssh: str = "", far_end: str = LOCAL_SSH):
        write_executable(home.parent / "bin" / "ssh", far_end)
        rsync = (f'#!/bin/sh\necho "$*" >> {shlex.quote(str(calls))}\n'
                 f'{fails}\nexec {REAL_RSYNC} "$@"\n')
        proc = run_backup(home, roots[0], DAY, rsync=rsync, overrides={
            "MIRROR_ROOT": str(roots[1]), "MIRROR_SSH": ssh, "STALL_S": STALL,
            "BACKUP_ATTEMPTS_FILE": str(log)})
        rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        return proc, rows, calls.read_text(encoding="utf-8").splitlines()

    return run


def test_every_copy_of_both_tiers_carries_the_stall_limit(night):
    proc, rows, calls = night()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert [(row["tier"], row["outcome"]) for row in rows] == [("local", "complete"),
                                                               ("offbox", "complete")]
    assert any("--delete-excluded" in call for call in calls), "the off-box copy was among them"
    assert len(calls) > 2 and all(f"--timeout={STALL}" in call.split() for call in calls), calls


def test_a_far_end_that_stops_answering_ends_the_offbox_copy_as_stalled(night, roots):
    """The real rsync against a far end that never speaks: the limit is rsync's, not a stub's."""
    began = time.monotonic()
    proc, rows, _calls = night(ssh="nas-under-test", far_end=SILENT_FAR_END)
    assert time.monotonic() - began < 60, "the copy waited on the far end, not on the stall limit"
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert [(row["tier"], row["outcome"]) for row in rows] == [("local", "complete"),
                                                               ("offbox", "failed")]
    kept = roots[0] / "failed-copies" / f"{DAY}-offbox.log"
    assert "io timeout" in kept.read_text(encoding="utf-8")
    assert rows[1]["note"] == (
        f"rsync exit 30: the copy moved nothing for {STALL}s and was ended as stalled "
        f"over ssh to nas-under-test; what rsync printed: {kept}")


def test_a_stalled_offbox_copy_through_a_share_says_so_too(night):
    _proc, rows, _calls = night(fails=f'case "$*" in *--delete-excluded*) {TIMED_OUT} ;; esac')
    assert rows[1]["outcome"] == "failed"
    assert rows[1]["note"].startswith(
        f"rsync exit 30: the copy moved nothing for {STALL}s and was ended as stalled; ")


def test_any_other_exit_is_not_called_a_stall(night):
    _proc, rows, _calls = night(fails='case "$*" in *--delete-excluded*) exit 23 ;; esac')
    assert rows[1]["note"].startswith("rsync exit 23") and "stalled" not in rows[1]["note"]


def test_a_stalled_local_copy_ends_the_walk_over_the_homes(night):
    """A disk that stopped answering would hold every later home for the same wait."""
    proc, rows, calls = night(fails=f'case "$*" in *"/./conversations/"*) {TIMED_OUT} ;; esac')
    assert proc.returncode == 1
    assert "/./conversations/" in calls[-1], "no home was copied after the one that stalled"
    assert [(row["tier"], row["outcome"]) for row in rows] == [("local", "failed")]
    assert rows[0]["note"].startswith(
        f"the copy of conversations moved nothing for {STALL}s and was ended as stalled; "
        "the homes after it were not tried")
    assert "the later homes are not tried" in proc.stderr
