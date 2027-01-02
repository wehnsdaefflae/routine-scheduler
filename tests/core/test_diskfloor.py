"""The disk floor: where it lies for a large and a small filesystem, which command a watch ends and
which it lets finish, and that nothing is ended on a measurement it could not take."""

import shutil
from pathlib import Path

import pytest

from fake_disk import GB, install
from rsched.core import diskfloor, scratch


@pytest.fixture(autouse=True)
def _every_ask_is_a_look(monkeypatch):
    monkeypatch.setattr(diskfloor, "LOOK_EVERY_S", 0)


def test_the_floor_is_a_fixed_figure_on_a_large_disk_and_a_share_of_a_small_one():
    """A figure meant for a large disk would close a small one for good."""
    assert diskfloor.floor(500 * GB) == diskfloor.FLOOR_BYTES == 5 * GB
    assert diskfloor.floor(8 * GB) == int(8 * GB * diskfloor.FLOOR_SHARE) < diskfloor.FLOOR_BYTES


def test_a_disk_that_fell_under_its_floor_while_the_command_ran_is_found(tmp_path, monkeypatch):
    disk = install(monkeypatch, free=20 * GB)
    watch = diskfloor.Watch((tmp_path,))
    assert watch.low() is None                       # plenty left: nothing to say
    disk.free = 3 * GB
    low = watch.low()
    assert low is not None and (low.free, low.floor) == (3 * GB, 5 * GB)
    assert watch.found == low
    assert "3.0 GB free, under its floor of 5.0 GB" in low.said
    disk.free = 9 * GB
    above = diskfloor.measured(tmp_path)
    assert above is not None and "9.0 GB free, above its floor of 5.0 GB" in above.said


def test_under_the_floor_a_command_that_frees_space_or_writes_little_is_let_finish(
        tmp_path, monkeypatch):
    """The way out of a full disk is a command that deletes: ending it too would leave none."""
    disk = install(monkeypatch, free=2 * GB)
    watch = diskfloor.Watch((tmp_path,))
    disk.free = 4 * GB                                # it deleted two gigabytes
    assert watch.low() is None
    disk.free = 2 * GB - diskfloor.SLACK_BYTES // 2   # it wrote a log on the way
    assert watch.low() is None
    disk.free = 2 * GB - 2 * diskfloor.SLACK_BYTES    # it is filling the disk after all
    assert watch.low() is not None


def test_a_disk_above_its_floor_is_never_found_however_much_it_lost(tmp_path, monkeypatch):
    disk = install(monkeypatch, free=80 * GB)
    watch = diskfloor.Watch((tmp_path,))
    disk.free = 6 * GB
    assert watch.low() is None


def test_a_disk_that_cannot_be_measured_gives_no_verdict(tmp_path, monkeypatch):
    """Nothing is ended on a guess: a folder that vanished mid-command is not a full disk."""
    install(monkeypatch, free=20 * GB)
    watch = diskfloor.Watch((tmp_path, tmp_path / "never-made"))

    def unreadable(_path: Path) -> None:
        raise OSError("gone")
    monkeypatch.setattr(shutil, "disk_usage", unreadable)
    assert watch.low() is None and diskfloor.measured(tmp_path) is None


def test_the_disk_is_measured_once_per_interval_however_often_it_is_asked(tmp_path, monkeypatch):
    disk = install(monkeypatch, free=20 * GB)
    monkeypatch.setattr(diskfloor, "LOOK_EVERY_S", 3600)
    watch = diskfloor.Watch((tmp_path,))
    disk.free = GB
    assert [watch.low() for _ in range(5)] == [None] * 5 and disk.looks == 1


def test_only_a_command_of_a_run_is_watched_and_its_note_names_the_scratch_folder(
        tmp_path, monkeypatch):
    """A command of the daemon's own has no run to tell, and its own temporary folder."""
    install(monkeypatch, free=GB)
    assert diskfloor.watch(tmp_path) is None
    with scratch.entered(tmp_path / "routine", "20270102-120000") as made:
        assert diskfloor.watch(tmp_path) is not None
        low = diskfloor.measured(made)
        assert low is not None
        note = diskfloor.note(low)
    assert str(made) in note and "Running it again ends the same way" in note
