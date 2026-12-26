"""Every attempt of `deploy/backup.sh` ends in one honest row, stamp and set of snapshots — the
ways a night goes wrong short of a signal (tests/deploy/test_backup_killed_attempt.py has those)."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from backup_builders import (
    REAL_RSYNC,
    assert_ok,
    day_range,
    leftovers,
    plant_snapshots,
    run_backup,
    share_root,
    snapshots,
)
from deploy_state_builders import instance_home
from helpers import write_executable

#: Runs the off-box half of an rsync or a shell script here, dropping ssh's flags and the host.
LOCAL_SSH = """#!/bin/sh
while [ $# -gt 0 ]; do
  case "$1" in -o|-i) shift 2 ;; -*) shift ;; *) break ;; esac
done
shift
exec "$@"
"""


@pytest.fixture
def home(tmp_path) -> Path:
    return instance_home(tmp_path)


@pytest.fixture
def tiers(tmp_path) -> Iterator[tuple[Path, Path]]:
    """The local root and the off-box one, both on a filesystem apart from the HOME's."""
    with share_root(tmp_path) as local:
        yield local, local.parent / "offbox" / "rsched-backup"


@pytest.fixture
def night(home, tmp_path, tiers):
    """One run of the script with both tiers on; returns the process and the rows it added."""
    log = tmp_path / "attempts.jsonl"

    def run(today: str = "2026-10-01", *, stubs: dict[str, str] | None = None,
            rsync: str | None = None, **overrides: str):
        local, offbox = tiers
        for name, body in (stubs or {}).items():
            write_executable(home.parent / "bin" / name, body)
        log.unlink(missing_ok=True)
        proc = run_backup(home, local, today, rsync=rsync, overrides={
            "MIRROR_ROOT": str(offbox), "BACKUP_ATTEMPTS_FILE": str(log), **overrides})
        rows = ([json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
                if log.is_file() else [])
        return proc, rows

    return run


def _outcomes(rows: list[dict]) -> list[tuple[str, str]]:
    return [(row["tier"], row["outcome"]) for row in rows]


def test_a_good_night_records_one_completion_per_tier_and_what_moved_off_box(night):
    proc, rows = night()
    assert_ok(proc)
    assert _outcomes(rows) == [("local", "complete"), ("offbox", "complete")]
    assert "bytes" in rows[1]["transferred"], rows


def test_an_offbox_rsync_that_fails_is_recorded_with_its_exit(night, tiers):
    fails_offbox = (f'#!/bin/sh\ncase "$*" in *--delete-excluded*)\n'
                    f'  echo "rsync error: timeout" >&2; exit 30 ;; esac\nexec {REAL_RSYNC} "$@"\n')
    proc, rows = night(rsync=fails_offbox)
    assert_ok(proc)
    assert _outcomes(rows) == [("local", "complete"), ("offbox", "failed")]
    assert rows[1]["note"] == "rsync exit 30"
    assert "rsync error: timeout" in proc.stderr
    assert not (tiers[1] / ".rsched-backup-completed").exists()


def test_a_home_that_does_not_copy_is_a_failed_attempt_naming_it(night):
    """Without a row the last one on file would be an earlier night's `complete`, which is then
    what a stale verdict quotes as the last attempt."""
    fails_one = (f'#!/bin/sh\ncase "$*" in *"/./conversations/"*) exit 23 ;; esac\n'
                 f'exec {REAL_RSYNC} "$@"\n')
    proc, rows = night(rsync=fails_one)
    assert proc.returncode == 1
    assert _outcomes(rows) == [("local", "failed")]
    assert "conversations" in rows[0]["note"]


def test_any_other_end_of_the_local_tier_is_a_failed_attempt_with_its_own_status(night, home):
    """A required home that is missing ends the script outside every place that records."""
    shutil.rmtree(home / "routines")
    proc, rows = night()
    assert proc.returncode == 1
    assert "MISSING" in proc.stderr
    assert _outcomes(rows) == [("local", "failed")]
    assert "exited 1" in rows[0]["note"]


def test_a_night_without_the_routines_home_does_not_create_it(night, home):
    """The attempt log lives inside that home, so writing the failed row must not bring the home back
    empty: the next night would find it, and snapshot nothing as a complete backup."""
    shutil.rmtree(home / "routines")
    log = str(home / "routines" / ".control" / "backup-attempts.jsonl")
    for _ in range(2):
        proc, _rows = night(BACKUP_ATTEMPTS_FILE=log)
        assert proc.returncode == 1
        assert "MISSING" in proc.stderr
        assert not (home / "routines").exists()


def test_a_refused_local_target_is_a_recorded_attempt(home, tmp_path):
    """An unplugged local disk ends the night before anything is stamped, so the row is its trace."""
    log = tmp_path / "attempts.jsonl"
    proc = run_backup(home, tmp_path / "unplugged" / "rsched-backup", "2026-10-01",
                   overrides={"BACKUP_ATTEMPTS_FILE": str(log)})
    assert proc.returncode == 1
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert _outcomes(rows) == [("local", "refused")]
    assert "not on a mounted disk" in rows[0]["note"]


def test_a_refused_offbox_target_is_recorded_and_costs_the_night_nothing(night, tmp_path):
    """An unmounted share is refused before any rsync. Without a row the file reads exactly as it
    does for a night where no off-box tier was configured."""
    doomed = tmp_path / "not-a-disk" / "rsched-backup"          # on the HOME's own filesystem
    proc, rows = night(MIRROR_ROOT=str(doomed))
    assert_ok(proc)
    assert _outcomes(rows) == [("local", "complete"), ("offbox", "refused")]
    assert "mounted" in rows[1]["note"]


def test_a_share_that_refuses_the_promotion_is_not_stamped_complete(night, tiers):
    """The off-box tier runs where a failing command does not end the script, so each step of the
    promotion has to stop the next: a stamp over a snapshot that never took its date would have
    the backup watch call the tier fresh."""
    offbox = tiers[1]
    assert_ok(night("2026-09-30")[0])
    before = (offbox / ".rsched-backup-completed").read_text(encoding="utf-8")
    refuses = (f'#!/bin/sh\ncase "$*" in *"{offbox}/snapshots/.in-progress"*) exit 1 ;; esac\n'
               f'exec {shutil.which("mv")} "$@"\n')
    proc, rows = night(stubs={"mv": refuses})
    assert_ok(proc)
    assert _outcomes(rows) == [("local", "complete"), ("offbox", "failed")]
    assert "OFF-BOX PROMOTION FAILED" in proc.stderr
    assert (offbox / ".rsched-backup-completed").read_text(encoding="utf-8") == before
    assert str((offbox / "latest").readlink()) == "snapshots/2026-09-30"
    assert leftovers(offbox) == [".in-progress"], "the next run carries on in it"


def test_retention_on_the_share_deletes_what_it_prunes(night, tiers):
    """A pruned snapshot is first renamed into a holding folder; leaving it there would keep every
    snapshot the share ever dropped."""
    offbox = tiers[1]
    plant_snapshots(offbox, *day_range(date(2026, 8, 1), date(2026, 9, 30)))
    proc, _ = night()
    assert_ok(proc)
    assert len(snapshots(offbox)) < 61
    assert leftovers(offbox) == []


@pytest.mark.slow
@pytest.mark.parametrize("ssh", ["", "nas-under-test"], ids=["share", "ssh"])
def test_a_second_run_the_same_day_still_links_the_offbox_copy(night, tiers, ssh):
    """The refreshed snapshot replaces the day's own, so it links against that one: copying it
    whole would cost a full transfer and share nothing with the earlier nights."""
    offbox = tiers[1]
    probe = "conversations/data.txt"
    stubs = {"ssh": LOCAL_SSH}
    assert_ok(night("2026-09-30", stubs=stubs, MIRROR_SSH=ssh)[0])
    assert_ok(night("2026-10-01", stubs=stubs, MIRROR_SSH=ssh)[0])
    assert_ok(night("2026-10-01", stubs=stubs, MIRROR_SSH=ssh)[0])
    first, second = (offbox / "snapshots" / day / probe for day in ("2026-09-30", "2026-10-01"))
    assert first.stat().st_ino == second.stat().st_ino
    assert leftovers(offbox) == []


def test_a_df_that_cannot_answer_costs_the_report_and_not_the_night(night):
    """The used space is read for a cost line, after which retention and the off-box tier run."""
    proc, rows = night(stubs={"df": "#!/bin/sh\nexit 1\n"})
    assert_ok(proc)
    assert _outcomes(rows) == [("local", "complete"), ("offbox", "complete")]
