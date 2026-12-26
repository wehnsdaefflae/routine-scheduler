"""The build stamp behind the console's reload banner: which commit the served checkout is at now, read
through git only when HEAD moved, because every open tab polls it.
"""

from __future__ import annotations

import pytest

from rsched.web.system import skew

STAMP = "423759d 2026-12-18"
COMMIT = "423759d9cafebabe1234567890abcdef12345678"
MOVED = "0000000deadbeef1234567890abcdef1234567890"


@pytest.fixture(autouse=True)
def uncached():
    skew.forget_disk_stamp()
    yield
    skew.forget_disk_stamp()


@pytest.fixture
def repo(tmp_path):
    """A checkout whose HEAD is a loose ref."""
    (tmp_path / ".git" / "refs" / "heads").mkdir(parents=True)
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (tmp_path / ".git" / "refs" / "heads" / "main").write_text(COMMIT + "\n", encoding="utf-8")
    return tmp_path


@pytest.fixture
def forks(monkeypatch) -> list[object]:
    """Every read that would have started a git process."""
    calls: list[object] = []
    monkeypatch.setattr(skew, "read_stamp", lambda repo: calls.append(repo) or STAMP)
    return calls


@pytest.fixture
def clock(monkeypatch) -> list[float]:
    now = [1000.0]
    monkeypatch.setattr(skew.time, "monotonic", lambda: now[0])
    return now


def test_an_unmoved_head_costs_one_read_however_long_it_is_polled(repo, forks, clock):
    for _ in range(50):
        clock[0] += skew.STAMP_TTL_S * 3
        assert skew.disk_stamp(repo) == STAMP
    assert len(forks) == 1


def test_a_moved_head_is_read_at_once(repo, forks, clock):
    skew.disk_stamp(repo)
    (repo / ".git" / "refs" / "heads" / "main").write_text(MOVED + "\n", encoding="utf-8")
    skew.disk_stamp(repo)
    assert len(forks) == 2


def test_a_head_that_cannot_be_read_is_asked_for_once_per_interval(tmp_path, forks, clock):
    """A worktree's `.git` is a file, and a deployment may have none."""
    for elapsed, reads in ((0.0, 1), (skew.STAMP_TTL_S / 2, 1), (skew.STAMP_TTL_S, 2)):
        clock[0] += elapsed
        assert skew.disk_stamp(tmp_path) == STAMP
        assert len(forks) == reads


def test_head_is_read_from_every_layout_and_never_raises(repo):
    git = repo / ".git"
    assert skew.head_commit(repo) == COMMIT                      # a loose ref
    (git / "refs" / "heads" / "main").unlink()
    (git / "packed-refs").write_text(
        "# pack-refs with: peeled fully-peeled sorted\n"
        f"{MOVED} refs/remotes/origin/main\n{COMMIT} refs/heads/main\n", encoding="utf-8")
    assert skew.head_commit(repo) == COMMIT                      # a packed one
    (git / "HEAD").write_text(COMMIT + "\n", encoding="utf-8")
    assert skew.head_commit(repo) == COMMIT                      # detached
    assert skew.head_commit(repo / "nowhere") == skew.head_commit(None) == ""


def test_what_is_published_is_the_stamp_and_never_the_detectors_commit(repo, forks):
    """The banner prints it."""
    assert skew.build_fields(repo, STAMP) == {"disk_build": STAMP, "build_skew": False}
    assert skew.build_fields(repo, "fab9f46 2026-10-19")["build_skew"] is True


def test_an_unknown_stamp_is_never_skew(monkeypatch):
    """Nobody could ever clear that banner."""
    assert skew.read_stamp(None) == ""
    for booted, disk, skewed in ((STAMP, MOVED, True), (STAMP, STAMP, False), ("", STAMP, False),
                                 (STAMP, "", False)):
        assert skew.stamps_skewed(booted, disk) is skewed
