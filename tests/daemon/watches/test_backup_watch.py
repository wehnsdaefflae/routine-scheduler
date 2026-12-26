"""The backup watch: the age of the completion stamp, tier by tier, and of an attempt that never
completed. What it cannot see it calls unknown, and a stale backup is filed once per episode.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from helpers import tmp_server
from rsched.core.paths import read_jsonl
from rsched.daemon.watches import backup
from rsched.health.stream import HEALTH_EVENTS_FILE
from rsched.readmodels import backup_state

NOW = datetime(2026, 10, 2, 4, 0, tzinfo=UTC)


def _stamp(root: Path, when: datetime | str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    text = when if isinstance(when, str) else when.isoformat()
    (root / backup_state.COMPLETED_STAMP).write_text(f"{text}\n", encoding="utf-8")
    return root


@pytest.mark.parametrize(("age_days", "state"), [
    (0, "ok"),
    (1, "ok"),
    (backup_state.STALE_AFTER_DAYS, "ok"),          # the window's edge is still ok
    (backup_state.STALE_AFTER_DAYS + 1, "stale"),
    (19, "stale"),
])
def test_the_verdict_follows_the_age_of_the_completion_stamp(tmp_path, age_days, state):
    root = _stamp(tmp_path / "share", NOW - timedelta(days=age_days))
    verdict, detail = backup_state.staleness(now=NOW, roots=[root])
    assert verdict == state, detail
    if state == "stale":
        assert "journalctl --user -u rsched-backup" in detail   # says what to read next


def _began(root: Path, when: datetime) -> None:
    (root / backup_state.STARTED_STAMP).write_text(f"{when.isoformat()}\n", encoding="utf-8")


@pytest.mark.parametrize(("began_hours_ago", "state"), [
    (None, "ok"),                                         # a backup.sh that stamps no attempt
    (30, "ok"),                                           # began before the completion it led to
    (1, "ok"),                                            # tonight's run is still going
    (backup_state.ATTEMPT_BOUND_HOURS - 0.5, "ok"),
    (backup_state.ATTEMPT_BOUND_HOURS + 0.5, "stale"),     # outlived the unit: it was killed
])
def test_an_attempt_that_outlived_the_unit_is_stale_the_morning_after(tmp_path, began_hours_ago,
                                                                      state):
    """The completion stamp of the night before is still inside its window. A started stamp newer
    than it, and older than any run may last, is a failed night, said the same morning."""
    root = _stamp(tmp_path / "share", NOW - timedelta(hours=29))
    if began_hours_ago is not None:
        _began(root, NOW - timedelta(hours=began_hours_ago))
    verdict, detail = backup_state.staleness(now=NOW, roots=[root])
    assert verdict == state, detail
    if state == "stale":
        assert "did not complete" in detail and "journalctl --user -u rsched-backup" in detail


def test_a_host_whose_every_attempt_failed_is_stale_not_unknown(tmp_path):
    """A readable attempt stamp proves that the share is visible, so the missing completion beside
    it is evidence and not an unmounted share."""
    root = tmp_path / "share"
    root.mkdir()
    _began(root, NOW - timedelta(hours=backup_state.ATTEMPT_BOUND_HOURS + 1))
    verdict, detail = backup_state.staleness(now=NOW, roots=[root])
    assert verdict == "stale" and "no snapshot has ever completed" in detail


def test_an_unreadable_stamp_is_unknown_and_never_claims_a_failure(tmp_path):
    """What the code has is "we cannot see it"; it may not assert a cause it cannot know."""
    for roots in ([tmp_path / "nothing-here"], []):
        verdict, detail = backup_state.staleness(now=NOW, roots=roots)
        assert verdict == "unknown", detail
    garbage = _stamp(tmp_path / "share", "not a timestamp at all")
    verdict, _detail = backup_state.staleness(now=NOW, roots=[garbage])
    assert verdict == "unknown"


def test_the_newest_stamp_across_roots_wins(tmp_path):
    """A host that moved its root keeps the old one behind, whose stale stamp must raise no alarm."""
    old = _stamp(tmp_path / "old", NOW - timedelta(days=19))
    new = _stamp(tmp_path / "new", NOW - timedelta(hours=2))
    assert backup_state.staleness(now=NOW, roots=[old, new])[0] == "ok"
    assert backup_state.staleness(now=NOW, roots=[new, old])[0] == "ok"


def test_rsched_mirror_is_read_before_the_default_root(tmp_path):
    roots = backup_state.backup_roots({"RSCHED_MIRROR": str(tmp_path / "elsewhere")})
    assert tmp_path / "elsewhere" in roots
    assert Path(backup_state.DEFAULT_ROOT) not in roots      # the override replaced it
    # both tiers by default: the local disk and the off-box share
    assert backup_state.backup_roots({}) == [Path(backup_state.DEFAULT_LOCAL_ROOT),
                                             Path(backup_state.DEFAULT_ROOT)]
    assert [label for label, _ in backup_state.backup_tiers({})] == ["local", "off-box"]


def test_neither_tier_masks_a_stale_other(tmp_path, monkeypatch):
    local = _stamp(tmp_path / "local", NOW - timedelta(hours=2))
    offbox = _stamp(tmp_path / "offbox", NOW - timedelta(days=19))
    monkeypatch.setattr(backup_state, "backup_roots", lambda env=None: [local, offbox])
    state, detail = backup_state.staleness(now=NOW)
    assert state == "stale", detail
    assert "off-box tier" in detail and "19 days ago" in detail
    assert f".control/{backup_state.ATTEMPTS_FILE}" in detail    # what a reader without a shell can open
    assert "local tier: ok" in detail        # and it says the other one is fine

    monkeypatch.setattr(backup_state, "backup_roots", lambda env=None: [offbox, local])
    state, detail = backup_state.staleness(now=NOW)
    assert state == "stale" and "local tier" in detail


def test_an_unseeable_tier_beside_a_fresh_one_is_reported_not_swallowed(tmp_path, monkeypatch):
    """The operator is told that the one is fine AND that the other could not be read."""
    local = _stamp(tmp_path / "local", NOW - timedelta(hours=2))
    monkeypatch.setattr(backup_state, "backup_roots",
                        lambda env=None: [local, tmp_path / "not-mounted"])
    state, detail = backup_state.staleness(now=NOW)
    assert state == "unknown", detail
    assert "off-box tier" in detail and "local tier: ok" in detail


async def test_a_stale_backup_is_filed_once_per_episode(tmp_path, monkeypatch):
    """One row per check would bury the stream the event exists to make legible."""
    server = tmp_server(tmp_path)
    root = _stamp(tmp_path / "share", datetime.now(UTC) - timedelta(days=19))
    monkeypatch.setattr(backup_state, "backup_roots", lambda env=None: [root])
    watch = backup.BackupWatch(server)

    for _ in range(5):
        await watch.check()
    stream = server.routines_home / ".control" / HEALTH_EVENTS_FILE
    rows = [r for r in read_jsonl(stream) if r.get("event") == "backup_stale"]
    assert len(rows) == 1, rows
    assert "days ago" in rows[0]["detail"]

    # fresh again → the memory clears, so the NEXT staleness is reported rather than swallowed
    _stamp(root, datetime.now(UTC))
    await watch.check()
    _stamp(root, datetime.now(UTC) - timedelta(days=19))
    await watch.check()
    rows = [r for r in read_jsonl(stream) if r.get("event") == "backup_stale"]
    assert len(rows) == 2, rows


async def test_the_check_never_takes_the_scheduler_down(tmp_path, monkeypatch):
    server = tmp_server(tmp_path)

    def boom(**_kw):
        raise OSError("the share wedged")

    monkeypatch.setattr(backup_state, "staleness", boom)
    await backup.BackupWatch(server).tick()
