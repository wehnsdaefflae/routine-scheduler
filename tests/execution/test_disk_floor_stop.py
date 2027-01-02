"""The seam ends a run's command that fills a disk under its floor: with its whole group, its own
exit code and a note that says what to do, and only then."""

import sys
from pathlib import Path

import pytest

from fake_disk import GB, install
from rsched.core import diskfloor, scratch
from rsched.execution.process import (
    ABORT_EXIT,
    CANCEL_EXIT,
    DISK_EXIT,
    TIMEOUT_EXIT,
    Jailed,
    run_jailed,
)
from rsched.redaction.captured_output import CapturedOutput

SLEEPER = [sys.executable, "-c", "import time; time.sleep(30)"]


@pytest.fixture(autouse=True)
def _look_at_once(monkeypatch):
    monkeypatch.setattr(diskfloor, "LOOK_EVERY_S", 0.05)


@pytest.fixture
def in_a_run(tmp_path):
    with scratch.entered(tmp_path / "routine", "20270102-120000") as made:
        yield made


def test_the_floor_has_its_own_code_between_the_abort_and_the_deadline():
    """A run told "timed out" tries again; this command would fill the disk again."""
    out = CapturedOutput("")
    assert DISK_EXIT > 0 and DISK_EXIT not in (0, TIMEOUT_EXIT, ABORT_EXIT, CANCEL_EXIT)
    assert Jailed(0, out, out, True, disk_low=True).exit_code == DISK_EXIT
    assert Jailed(0, out, out, False, aborted=True, disk_low=True).exit_code == ABORT_EXIT


def test_a_command_that_fills_the_disk_under_its_floor_is_ended_and_told_why(
        tmp_path, monkeypatch, in_a_run):
    disk = install(monkeypatch, free=20 * GB)
    disk.after_first = 2 * GB
    res = run_jailed(SLEEPER, env={}, cwd=tmp_path, timeout=30, label="util 'fetcher'")
    assert res.disk_low is True and res.exit_code == DISK_EXIT
    assert res.timed_out is False and res.aborted is False and res.cancelled is False
    note = str(res.stderr)
    assert "util 'fetcher' was ended after" in note and "process group terminated" in note
    assert "2.0 GB free, under its floor of 5.0 GB" in note
    assert str(in_a_run) in note and "Running it again ends the same way" in note


def test_a_command_is_let_finish_while_the_disk_has_room(tmp_path, monkeypatch, in_a_run):
    install(monkeypatch, free=20 * GB)
    res = run_jailed([sys.executable, "-c", "import time; time.sleep(0.4); print('done')"],
                     env={}, cwd=tmp_path, timeout=30)
    assert res.exit_code == 0 and res.disk_low is False and "done" in res.stdout


def test_under_the_floor_a_command_that_does_not_fill_the_disk_runs_to_its_end(
        tmp_path, monkeypatch, in_a_run):
    """What a run does about a full disk is run a command, so one must still be able to."""
    install(monkeypatch, free=GB)
    res = run_jailed([sys.executable, "-c", "import time; time.sleep(0.4); print('freed')"],
                     env={}, cwd=tmp_path, timeout=30)
    assert res.exit_code == 0 and "freed" in res.stdout


def test_a_command_with_no_run_behind_it_is_not_watched(tmp_path, monkeypatch):
    disk = install(monkeypatch, free=20 * GB)
    disk.after_first = GB
    assert scratch.current() is None
    res = run_jailed([sys.executable, "-c", "import time; time.sleep(0.4)"],
                     env={}, cwd=tmp_path, timeout=30)
    assert res.exit_code == 0 and disk.looks == 0


def test_the_floor_ends_everything_the_command_started(tmp_path, monkeypatch, in_a_run):
    disk = install(monkeypatch, free=20 * GB)
    kid = tmp_path / "kid"

    def usage(path: Path):
        found = disk.usage(path)
        if kid.exists() and kid.read_text(encoding="utf-8").strip():
            disk.free = GB
        return found
    monkeypatch.setattr("shutil.disk_usage", usage)
    res = run_jailed(["bash", "-c", "sleep 60 & echo $! > kid; wait"],
                     env={"PATH": "/usr/bin:/bin"}, cwd=tmp_path, timeout=30)
    assert res.disk_low is True
    pid = int(kid.read_text(encoding="utf-8"))
    try:
        state = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(") ", 1)[1][0]
    except OSError:
        state = "gone"
    assert state in ("gone", "Z")
