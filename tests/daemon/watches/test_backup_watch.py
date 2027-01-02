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


def _beat(home: Path, when: datetime) -> None:
    """The heartbeat a running backup stamps under the routines home."""
    (home / ".control").mkdir(parents=True, exist_ok=True)
    (home / ".control" / backup_state.ALIVE_FILE).write_text(f"{when.isoformat()}\n",
                                                             encoding="utf-8")


@pytest.mark.parametrize(("began_hours_ago", "beat_minutes_ago", "state"), [
    (None, None, "ok"),                 # a backup.sh that stamps no attempt
    (30, None, "ok"),                   # began before the completion it led to
    (1, 0, "ok"),                       # tonight's run is still going
    (40, 0, "ok"),                      # and so is one that has run for days: no age ends it
    (40, 9, "ok"),                      # a few of the guard's looks were late
    (1, 11, "stale"),                   # its heartbeat stopped: the run is gone without a row
    (1, None, "stale"),                 # it never stamped one
    (0.1, None, "ok"),                  # it began a moment ago, before the first stamp
])
def test_an_open_attempt_is_stale_once_its_run_is_gone_and_never_for_its_age(
        tmp_path, began_hours_ago, beat_minutes_ago, state):
    """No time limit ends a run, so how long an attempt has been open says nothing. What says it
    died without a row is the heartbeat its run stamps while it lives."""
    root = _stamp(tmp_path / "share", NOW - timedelta(hours=29 if began_hours_ago != 40 else 50))
    if began_hours_ago is not None:
        _began(root, NOW - timedelta(hours=began_hours_ago))
    if beat_minutes_ago is not None:
        _beat(tmp_path, NOW - timedelta(minutes=beat_minutes_ago))
    verdict, detail = backup_state.staleness(now=NOW, roots=[root], routines_home=tmp_path)
    assert verdict == state, detail
    if state == "stale":
        assert "left no row" in detail and "journalctl --user -u rsched-backup" in detail


def test_a_heartbeat_that_cannot_be_read_claims_nothing(tmp_path):
    """A stamp caught between its truncation and its write is no evidence that the run died, and
    without a routines home there is no heartbeat to ask."""
    root = _stamp(tmp_path / "share", NOW - timedelta(hours=29))
    _began(root, NOW - timedelta(hours=1))
    assert backup_state.staleness(now=NOW, roots=[root]).state == "ok"
    (tmp_path / ".control").mkdir()
    (tmp_path / ".control" / backup_state.ALIVE_FILE).write_text("", encoding="utf-8")
    assert backup_state.staleness(now=NOW, roots=[root], routines_home=tmp_path).state == "ok"


def test_a_host_whose_every_attempt_failed_is_stale_not_unknown(tmp_path):
    """A readable attempt stamp proves that the share is visible, so the missing completion beside
    it is evidence and not an unmounted share."""
    root = tmp_path / "share"
    root.mkdir()
    _began(root, NOW - timedelta(hours=7))
    verdict, detail = backup_state.staleness(now=NOW, roots=[root], routines_home=tmp_path)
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


def test_each_tier_is_looked_for_where_the_instance_says_it_goes(tmp_path):
    """The environment first, then the settings file the backup script reads too."""
    settings = tmp_path / "backup.instance"
    settings.write_text("# this host's\nRSCHED_BACKUP_LOCAL=/disk/b\nRSCHED_MIRROR=/share/b\n"
                        "RSCHED_MIRROR_SSH_ROOT=/far/end\n", encoding="utf-8")
    env = {"RSCHED_BACKUP_SETTINGS_FILE": str(settings)}
    assert backup_state.backup_tiers(env) == [("local", Path("/disk/b")), ("off-box", Path("/share/b"))]
    assert backup_state.backup_tiers({**env, "RSCHED_MIRROR": "/elsewhere"})[1] == \
        ("off-box", Path("/elsewhere"))


@pytest.mark.parametrize(("env", "tiers"), [
    ({}, [("local", None), ("off-box", None)]),
    ({"RSCHED_BACKUP_LOCAL": "/d"}, [("local", Path("/d")), ("off-box", None)]),
    ({"RSCHED_MIRROR": "/s"}, [("local", None), ("off-box", Path("/s"))]),
    ({"RSCHED_BACKUP_LOCAL": "/d", "RSCHED_MIRROR": ""}, [("local", Path("/d"))]),
    ({"RSCHED_BACKUP_LOCAL": "/d", "RSCHED_MIRROR": "/d"}, [("local", Path("/d"))]),
])
def test_a_tier_nobody_configured_is_told_from_one_switched_off(tmp_path, env, tiers):
    gone = str(tmp_path / "no-such-file")
    assert backup_state.backup_tiers({"RSCHED_BACKUP_SETTINGS_FILE": gone, **env}) == tiers


def test_a_missing_offbox_target_is_named_and_never_read_as_a_good_backup(tmp_path, monkeypatch):
    local = _stamp(tmp_path / "local", NOW - timedelta(hours=2))
    monkeypatch.setenv("RSCHED_BACKUP_LOCAL", str(local))
    state, detail = backup_state.staleness(now=NOW)
    assert state == "unknown" and detail.startswith("off-box tier: no target is configured")
    assert "`RSCHED_MIRROR`" in detail and "local tier: ok" in detail

    _stamp(local, NOW - timedelta(days=19))
    state, detail = backup_state.staleness(now=NOW)
    assert state == "stale" and "off-box tier: not configured" in detail

    _stamp(local, NOW - timedelta(hours=2))
    monkeypatch.setenv("RSCHED_MIRROR", "")
    state, detail = backup_state.staleness(now=NOW)
    assert state == "ok" and "runs the local tier alone" in detail


def test_neither_tier_masks_a_stale_other(tmp_path, monkeypatch):
    local = _stamp(tmp_path / "local", NOW - timedelta(hours=2))
    offbox = _stamp(tmp_path / "offbox", NOW - timedelta(days=19))
    monkeypatch.setattr(backup_state, "backup_tiers",
                        lambda env=None: [("local", local), ("off-box", offbox)])
    state, detail = backup_state.staleness(now=NOW)
    assert state == "stale", detail
    assert "off-box tier" in detail and "19 days ago" in detail
    assert f".control/{backup_state.ATTEMPTS_FILE}" in detail    # what a reader without a shell can open
    assert "local tier: ok" in detail        # and it says the other one is fine

    monkeypatch.setattr(backup_state, "backup_tiers",
                        lambda env=None: [("local", offbox), ("off-box", local)])
    state, detail = backup_state.staleness(now=NOW)
    assert state == "stale" and "local tier" in detail


def test_an_unseeable_tier_beside_a_fresh_one_is_reported_not_swallowed(tmp_path, monkeypatch):
    """The operator is told that the one is fine AND that the other could not be read."""
    local = _stamp(tmp_path / "local", NOW - timedelta(hours=2))
    monkeypatch.setattr(backup_state, "backup_tiers",
                        lambda env=None: [("local", local), ("off-box", tmp_path / "not-mounted")])
    state, detail = backup_state.staleness(now=NOW)
    assert state == "unknown", detail
    assert "off-box tier" in detail and "local tier: ok" in detail


async def test_a_stale_backup_is_filed_once_per_episode(tmp_path, monkeypatch):
    """One row per check would bury the stream the event exists to make legible."""
    server = tmp_server(tmp_path)
    root = _stamp(tmp_path / "share", datetime.now(UTC) - timedelta(days=19))
    monkeypatch.setattr(backup_state, "backup_tiers", lambda env=None: [("local", root)])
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
