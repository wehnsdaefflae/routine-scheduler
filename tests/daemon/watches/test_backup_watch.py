"""Nothing in this product read backup state, so three weeks of no backup passed in silence."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from helpers import tmp_server
from rsched.core.paths import read_jsonl
from rsched.daemon.watches import backup
from rsched.health.stream import HEALTH_EVENTS_FILE
from rsched.health.vocab import BLOCKED_EVENTS
from rsched.readmodels import backup_state

DEPLOY = Path(__file__).resolve().parent.parent.parent.parent / "deploy"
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
    (19, "stale"),                                  # the real outage, 2026-09-12 to 10-01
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
    """2026-10-24 to 10-29: every night was killed at the unit's limit, yet the completion stamp
    stayed inside the three-day window until day three — and `rsched postdeploy` on 10-25 read it
    as PASS with two failed runs already in the journal. A started stamp newer than the completion
    and older than any run may last is a failed night, said the same morning."""
    root = _stamp(tmp_path / "share", NOW - timedelta(hours=29))
    if began_hours_ago is not None:
        _began(root, NOW - timedelta(hours=began_hours_ago))
    verdict, detail = backup_state.staleness(now=NOW, roots=[root])
    assert verdict == state, detail
    if state == "stale":
        assert "did not complete" in detail and "journalctl --user -u rsched-backup" in detail


def test_a_host_whose_every_attempt_failed_is_stale_not_unknown(tmp_path):
    """No completion stamp used to mean `unknown` — but a readable ATTEMPT stamp proves the share is
    visible, so the absence of a completion beside it is evidence, not an unmounted share."""
    root = tmp_path / "share"
    root.mkdir()
    _began(root, NOW - timedelta(hours=backup_state.ATTEMPT_BOUND_HOURS + 1))
    verdict, detail = backup_state.staleness(now=NOW, roots=[root])
    assert verdict == "stale" and "no snapshot has ever completed" in detail


def test_the_attempt_bound_is_the_units_time_limit():
    """The inference is only as true as this equality: a bound shorter than the unit calls a
    running backup failed, a longer one reports a killed night hours late."""
    backup = (DEPLOY / "rsched-backup.service").read_text(encoding="utf-8")
    assert f"TimeoutStartSec={backup_state.ATTEMPT_BOUND_HOURS}h" in backup.splitlines()
    assert f'> "${{ROOT}}/{backup_state.STARTED_STAMP}"' in \
        (DEPLOY / "backup.sh").read_text(encoding="utf-8")


#: The longest attempt this instance has recorded as COMPLETE, in hours — read off its own
#: `.control/backup-attempts.jsonl` (15,742 s on the off-box tier). Raise it when a longer
#: healthy night is measured, and raise the bound with it.
LONGEST_HEALTHY_ATTEMPT_HOURS = 4.37


def test_the_bound_outlives_the_longest_healthy_attempt_this_instance_has_recorded():
    """A bound under a healthy duration does not merely report late — it files a stale verdict
    EVERY night while nothing is wrong, and an alarm that fires on healthy behaviour teaches its
    reader to ignore the one that matters. The bound grew out from under the real durations once
    already, silently, because nothing compared the two: a four-hour bound against an off-box
    tier whose successful runs had reached 4.37 hours.
    """
    assert backup_state.ATTEMPT_BOUND_HOURS > LONGEST_HEALTHY_ATTEMPT_HOURS, (
        f"the bound ({backup_state.ATTEMPT_BOUND_HOURS}h) is not longer than the longest "
        f"attempt that COMPLETED ({LONGEST_HEALTHY_ATTEMPT_HOURS}h), so a healthy night reads "
        "as a failed one — raise both the bound and the unit's TimeoutStartSec, and mind that "
        "the off-box tier starts at 01:01 while tag-fs feeds from the same share at 07:15")


def test_an_unreadable_stamp_is_unknown_and_never_claims_a_failure(tmp_path):
    """An unmounted share must not read as a failed backup: the reading the code has is "we cannot
    see it", and asserting a cause it cannot know is the invention F480 removed from the boot reap.
    """
    for roots in ([tmp_path / "nothing-here"], []):
        verdict, detail = backup_state.staleness(now=NOW, roots=roots)
        assert verdict == "unknown", detail
    garbage = _stamp(tmp_path / "share", "not a timestamp at all")
    verdict, _detail = backup_state.staleness(now=NOW, roots=[garbage])
    assert verdict == "unknown"


def test_the_newest_stamp_across_roots_wins(tmp_path):
    """A host that moved its root with a drop-in keeps the old one behind: the freshest readable
    stamp is the instance's state, so a stale leftover cannot raise a false alarm."""
    old = _stamp(tmp_path / "old", NOW - timedelta(days=19))
    new = _stamp(tmp_path / "new", NOW - timedelta(hours=2))
    assert backup_state.staleness(now=NOW, roots=[old, new])[0] == "ok"
    assert backup_state.staleness(now=NOW, roots=[new, old])[0] == "ok"


def test_rsched_mirror_is_read_before_the_default_root(tmp_path):
    roots = backup_state.backup_roots({"RSCHED_MIRROR": str(tmp_path / "elsewhere")})
    assert tmp_path / "elsewhere" in roots
    assert Path(backup_state.DEFAULT_ROOT) not in roots      # the override replaced it
    # BOTH TIERS by default since R3204: the local disk and the off-box share.
    assert backup_state.backup_roots({}) == [Path(backup_state.DEFAULT_LOCAL_ROOT),
                                             Path(backup_state.DEFAULT_ROOT)]
    assert [label for label, _ in backup_state.backup_tiers({})] == ["local", "off-box"]


def test_a_fresh_local_tier_never_masks_a_stale_offbox_one(tmp_path, monkeypatch):
    """R3204 step 4, and the reason the two tiers are judged apart."""
    local = _stamp(tmp_path / "local", NOW - timedelta(hours=2))
    offbox = _stamp(tmp_path / "offbox", NOW - timedelta(days=19))
    monkeypatch.setattr(backup_state, "backup_roots", lambda env=None: [local, offbox])
    state, detail = backup_state.staleness(now=NOW)
    assert state == "stale", detail
    assert "off-box tier" in detail and "19 days ago" in detail
    assert "local tier: ok" in detail        # and it says the other one is fine

    # The symmetric case: a healthy off-box tier does not excuse a local one that stopped.
    monkeypatch.setattr(backup_state, "backup_roots", lambda env=None: [offbox, local])
    state, detail = backup_state.staleness(now=NOW)
    assert state == "stale" and "local tier" in detail


def test_an_unseeable_tier_beside_a_fresh_one_is_reported_not_swallowed(tmp_path, monkeypatch):
    """A tier whose disk is not mounted where the daemon runs claims nothing — `unknown`, never
    `stale` (F480). But it must not vanish either: the operator is told the other tier is fine
    AND that this one could not be read."""
    local = _stamp(tmp_path / "local", NOW - timedelta(hours=2))
    monkeypatch.setattr(backup_state, "backup_roots",
                        lambda env=None: [local, tmp_path / "not-mounted"])
    state, detail = backup_state.staleness(now=NOW)
    assert state == "unknown", detail
    assert "off-box tier" in detail and "local tier: ok" in detail


async def test_a_stale_snapshot_is_filed_once_a_day_not_once_a_tick(tmp_path, monkeypatch):
    """The daemon checks every CHECK_EVERY_S. One row per check would bury the stream this event exists to make
    legible — the rule `tickguard` already applies to a failing item."""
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
    await backup.BackupWatch(server).tick()      # no raise is the assertion


def test_the_event_is_in_the_vocabulary_the_console_renders():
    """An event absent from BLOCKED_EVENTS is read by nobody — exactly how `prompt_oversize_shrunk`
    and `trigger_capped` were written for weeks and surfaced nowhere."""
    assert "backup_stale" in BLOCKED_EVENTS
    assert "snapshot" in BLOCKED_EVENTS["backup_stale"]


def test_the_failure_unit_exists_and_the_backup_unit_starts_it():
    """The half that still works when this daemon is down. It must take its credentials from the
    instance's own secrets store rather than carrying a token, and must not turn a missing topic into
    a second failure."""
    unit = (DEPLOY / "rsched-backup-failed.service").read_text(encoding="utf-8")
    backup = (DEPLOY / "rsched-backup.service").read_text(encoding="utf-8")
    assert "OnFailure=rsched-backup-failed.service" in backup
    assert "EnvironmentFile=-%h/.config/routine-scheduler/secrets.env" in unit
    assert "NTFY_URL" in unit and "NTFY_TOPIC" in unit
    assert "exit 0" in unit            # no topic set → says so, does not fail
    assert "ntfy.sh" not in unit       # the URL comes from the store, never hardcoded


def test_the_push_commands_dollars_reach_bash_not_systemd():
    """systemd expands `${VAR}` in ExecStart itself and could not parse `${NTFY_URL%/}`: curl got an
    empty host and exited 3, so the push never once arrived (first real firing, 2026-10-29). Every
    `$` and `%` in the command must be doubled, so bash is what reads them."""
    unit = (DEPLOY / "rsched-backup-failed.service").read_text(encoding="utf-8")
    command = unit[unit.index("ExecStart="):].split("\n\n", 1)[0]
    assert "$" not in command.replace("$$", ""), command
    assert "%" not in command.replace("%%", ""), command
