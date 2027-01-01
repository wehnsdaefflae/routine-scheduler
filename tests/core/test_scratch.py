"""A run's scratch folder: what entering it puts in force and gives back, what a planted link
gets, and which folders are overdue."""

import os
import tempfile
import time

from rsched.core import scratch


def test_entering_puts_the_folder_in_force_and_leaving_gives_back_what_was(tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", "/somewhere/else")
    monkeypatch.delenv("TEMP", raising=False)
    before = tempfile.tempdir
    with scratch.entered(tmp_path / "routine", "20270101-120000") as made:
        assert made.parent == tmp_path / ".scratch" and made.is_dir()
        assert scratch.current() == made
        assert {os.environ[name] for name in scratch.VARS} == {str(made)}
        assert tempfile.gettempdir() == str(made)
        assert tempfile.mkstemp()[1].startswith(str(made))
    assert scratch.current() is None and tempfile.tempdir == before
    assert os.environ["TMPDIR"] == "/somewhere/else" and "TEMP" not in os.environ


def test_the_path_is_short_whatever_the_routine_is_called_and_one_runs_own(tmp_path):
    """A program that puts a socket in its temporary folder has some hundred characters for the
    whole path, and a browser gives up where it is longer: the folder's name may not grow with
    the routine's. Every leg of a run finds the same one, and no two runs share one."""
    long_name = tmp_path / ("a-routine-with-a-very-long-name-" * 3)
    made = scratch.folder(long_name, "20270101-120000")
    assert len(made.name) == 12 and made.parent == tmp_path / ".scratch"
    assert made == scratch.folder(long_name, "20270101-120000")
    others = {scratch.folder(long_name, "20270101-120001"),
              scratch.folder(tmp_path / "other", "20270101-120000")}
    assert len(others | {made}) == 3


def test_a_link_planted_at_either_level_is_removed_and_never_followed(tmp_path):
    """A routine that may write its whole home can leave a link where the next leg's scratch
    goes: following it would make some other folder the run's temporary one."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    (home / ".scratch").symlink_to(elsewhere)
    with scratch.entered(home / "routine", "r1") as made:
        assert not (home / ".scratch").is_symlink() and made.is_dir()
    made.rmdir()
    made.symlink_to(elsewhere)
    with scratch.entered(home / "routine", "r1") as again:
        assert not again.is_symlink() and again.is_dir()
    assert list(elsewhere.iterdir()) == []


def test_removing_takes_the_folder_but_never_a_links_target(tmp_path):
    with scratch.entered(tmp_path / "routine", "r1") as made:
        (made / "deep" / "er").mkdir(parents=True)
        (made / "deep" / "er" / "file.bin").write_bytes(b"x" * 10)
    scratch.remove(tmp_path / "routine", "r1")
    assert not made.exists()
    scratch.remove(tmp_path / "routine", "r1")          # gone already: costs nothing

    kept = tmp_path / "kept"
    kept.mkdir()
    (kept / "precious").write_text("p")
    made.symlink_to(kept)
    scratch.remove(tmp_path / "routine", "r1")
    assert (kept / "precious").read_text() == "p" and not made.is_symlink()


def test_a_folder_is_overdue_once_nobody_came_back_in_time_and_never_while_its_run_works(
        tmp_path):
    made = {}
    for run in ("live", "fresh", "stale"):
        with scratch.entered(tmp_path / "routine", run) as folder:
            made[run] = folder
    long_ago = time.time() - scratch.KEPT_S - 60
    for run in ("live", "stale"):
        os.utime(made[run], (long_ago, long_ago))

    assert scratch.overdue(tmp_path, active=frozenset({made["live"]})) == [made["stale"]]
    # a leg that takes the folder up again starts the wait over
    with scratch.entered(tmp_path / "routine", "stale"):
        pass
    assert scratch.overdue(tmp_path, active=frozenset()) == [made["live"]]
    assert scratch.overdue(tmp_path / "no-such-home", active=frozenset()) == []
