"""The `git log` subprocess `/api/status` used to spawn on a schedule, and no longer does while
HEAD has not moved. tests/test_asset_skew.py owns the SKEW behaviour; this module owns its COST,
which is why it is separate: a TTL bounds how often the fork happens, never that it happens, and
`/api/status` is polled every 2 s by Settings' restart watch — so a quiet checkout paid a fork
every 10 s forever. On 2026-12-17 that put eleven status requests over the slow threshold, the
worst at 24.7 s, with the server's own stack samples caught inside `_execute_child` 17 of 20
times.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from rsched.web import assetskew

STAMP = "423759d 2026-12-18"
COMMIT = "423759d9cafebabe1234567890abcdef12345678"
MOVED = "0000000deadbeef1234567890abcdef1234567890"


@pytest.fixture
def repo(tmp_path) -> Path:
    """A checkout whose HEAD is a loose ref — the ordinary shape of the served tree."""
    (tmp_path / ".git" / "refs" / "heads").mkdir(parents=True)
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (tmp_path / ".git" / "refs" / "heads" / "main").write_text(COMMIT + "\n", encoding="utf-8")
    assetskew.forget_disk_stamp()
    yield tmp_path
    assetskew.forget_disk_stamp()


@pytest.fixture
def forks(monkeypatch) -> list[object]:
    """Every `read_stamp` call — i.e. every git subprocess the stamp would have spawned."""
    calls: list[object] = []

    def counted(repo):
        calls.append(repo)
        return STAMP

    monkeypatch.setattr(assetskew, "read_stamp", counted)
    return calls


def test_an_unchanged_head_costs_no_fork_however_old_the_cache_is(repo, forks, monkeypatch):
    """The defect itself: the TTL expiring used to mean another `git log`, forever."""
    assert assetskew.disk_stamp(repo) == STAMP
    assert len(forks) == 1, "the first reading must read"

    clock = [1000.0]
    monkeypatch.setattr(assetskew.time, "monotonic", lambda: clock[0])
    for _ in range(50):
        clock[0] += assetskew.STAMP_TTL_S * 3     # every poll is past the TTL
        assert assetskew.disk_stamp(repo) == STAMP
    assert len(forks) == 1, f"50 polls past the TTL cost {len(forks) - 1} forks"


def test_a_moved_head_is_read_at_once(repo, forks):
    """The skew banner must not go stale: a new commit is a new reading on the next poll, with
    no TTL to wait out.
    """
    assert assetskew.disk_stamp(repo) == STAMP
    (repo / ".git" / "refs" / "heads" / "main").write_text(MOVED + "\n", encoding="utf-8")
    assert assetskew.disk_stamp(repo) == STAMP
    assert len(forks) == 2, "a moved HEAD must be read, not served from the cache"


def test_a_checkout_whose_head_cannot_be_read_still_gets_the_ttl(tmp_path, forks, monkeypatch):
    """No ref file at all (a worktree's `.git` FILE, a non-files ref backend, no git at all):
    the detector answers '' and the behaviour falls back to exactly the old TTL cache.
    """
    assetskew.forget_disk_stamp()
    clock = [1000.0]
    monkeypatch.setattr(assetskew.time, "monotonic", lambda: clock[0])
    assert assetskew.disk_stamp(tmp_path) == STAMP
    assert assetskew.disk_stamp(tmp_path) == STAMP
    assert len(forks) == 1, "inside the TTL, one reading"
    clock[0] += assetskew.STAMP_TTL_S * 2
    assert assetskew.disk_stamp(tmp_path) == STAMP
    assert len(forks) == 2, "past the TTL, an unreadable HEAD must re-read"
    assetskew.forget_disk_stamp()


def test_head_commit_reads_the_three_layouts_and_never_raises(tmp_path):
    """Detached HEAD, a packed ref, and a path that is not a checkout at all."""
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text(COMMIT + "\n", encoding="utf-8")
    assert assetskew.head_commit(tmp_path) == COMMIT

    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (tmp_path / ".git" / "packed-refs").write_text(
        "# pack-refs with: peeled fully-peeled sorted\n"
        f"{MOVED} refs/remotes/origin/main\n{COMMIT} refs/heads/main\n", encoding="utf-8")
    assert assetskew.head_commit(tmp_path) == COMMIT

    assert assetskew.head_commit(tmp_path / "nowhere") == ""
    assert assetskew.head_commit(None) == ""


def test_the_detector_never_becomes_the_published_stamp(repo, forks):
    """A commit is not a stamp: what `/api/status` publishes stays `read_stamp`'s '<short> <date>'
    reading, so the console's banner text cannot silently change shape.
    """
    assert assetskew.disk_stamp(repo) == STAMP
    assert assetskew.head_commit(repo) == COMMIT
    assert assetskew.status_fields(repo, STAMP) == {"disk_build": STAMP, "build_skew": False}
