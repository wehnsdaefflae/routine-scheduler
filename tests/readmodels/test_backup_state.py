"""What the backup's own marks say: current, stale, or unknown because this process may not look. A
refused stamp and an absent one are told apart, and a stale verdict carries what the tier's last
attempt cost, from a record a sandboxed run can read."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from backup_builders import backup_source
from held_clock import NOW, ago
from rsched.readmodels import backup_state
from rsched.readmodels.backup_state import (
    ALIVE_FILE,
    ATTEMPTS_FILE,
    COMPLETED_STAMP,
    STARTED_STAMP,
    attempt_detail,
    attempts_path,
    newest_attempt,
)


def _stamp(root, text: str = "2026-11-06T01:00:00+01:00", name: str = COMPLETED_STAMP):
    root.mkdir(parents=True, exist_ok=True)
    path = root / name
    path.write_text(text, encoding="utf-8")
    return path


def _record(home: Path, rows: list[dict]) -> None:
    path = home / ".control" / ATTEMPTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


@pytest.mark.parametrize("refuse", ["the directory", "the stamp file"])
def test_a_refused_directory_and_a_refused_file_both_name_the_root(tmp_path, refuse):
    """They fail at different moments of one read and mean the same: this process may not look. The
    root is what a person can act on."""
    root = tmp_path / "usb"
    stamp = _stamp(root)
    target = root if refuse == "the directory" else stamp
    target.chmod(0o000)
    try:
        when, which, blocked = backup_state.newest_stamp(
            backup_state.COMPLETED_STAMP, [root])
    finally:
        target.chmod(0o700)

    assert (when, which) == (None, None)
    assert [p for p, _ in blocked] == [root]


def test_an_absent_stamp_is_not_a_refused_one(tmp_path):
    """Or every missing backup would read as a permission problem."""
    root = tmp_path / "empty"
    root.mkdir()

    when, which, blocked = backup_state.newest_stamp(backup_state.COMPLETED_STAMP, [root])

    assert (when, which) == (None, None)
    assert not blocked


def test_a_refused_stamp_is_unknown_and_says_it_could_not_be_read(tmp_path):
    """Nothing is claimed about the backup either way, so which of the two it was has to be in the
    words."""
    root = tmp_path / "usb"
    _stamp(root)
    root.chmod(0o000)
    try:
        state, detail = backup_state.staleness(NOW, [root])
    finally:
        root.chmod(0o700)

    assert state == "unknown"
    assert "could not be read" in detail
    assert str(root) in detail
    assert "may not be mounted" not in detail


def test_an_absent_stamp_is_unknown_and_suggests_the_mount(tmp_path):
    """The common case: a share that is not mounted, or a backup that never ran."""
    root = tmp_path / "empty"
    root.mkdir()

    state, detail = backup_state.staleness(NOW, [root])

    assert state == "unknown"
    assert "may not be mounted" in detail
    assert "could not be read" not in detail


@pytest.mark.parametrize(("completed", "started", "state"), [
    pytest.param(ago(days=1), ago(days=1, minutes=40), "ok", id="last-nights-snapshot"),
    pytest.param(ago(days=3), ago(days=3), "ok", id="one-missed-night-is-no-alarm"),
    pytest.param(ago(days=3, hours=1), ago(days=3, hours=1), "stale", id="none-for-days"),
    pytest.param(ago(days=2), ago(40), "ok", id="the-newest-still-runs"),
    pytest.param(ago(days=2), ago(1), "stale", id="the-newest-died-without-a-row"),
])
def test_a_snapshot_is_current_until_one_is_missed_for_days_or_an_attempt_dies(
        tmp_path, completed, started, state):
    """Two ways to be stale: nothing completed inside the window, or an attempt with no completion
    after it whose run is gone. A backup that is still running is neither, however long it runs."""
    _stamp(tmp_path / "root", completed)
    _stamp(tmp_path / "root", started, name=STARTED_STAMP)
    if state == "ok":
        _stamp(tmp_path / ".control", ago(minutes=1), name=ALIVE_FILE)
    assert backup_state.staleness(NOW, [tmp_path / "root"], routines_home=tmp_path).state == state


def test_an_attempt_that_died_names_the_readable_record_before_the_journal(tmp_path):
    """A sandboxed run can open the record and not the unit's journal, so it is told where to look
    first."""
    _stamp(tmp_path / "root", ago(7), name=STARTED_STAMP)
    state, detail = backup_state.staleness(NOW, [tmp_path / "root"], routines_home=tmp_path)
    assert state == "stale" and "no snapshot has ever completed" in detail
    assert 0 < detail.index(f".control/{ATTEMPTS_FILE}") < detail.index("journalctl")


@pytest.fixture
def offbox(tmp_path, monkeypatch) -> Path:
    """An instance of two tiers: the local one complete an hour ago, the off-box one complete
    last night with an attempt begun two hours ago. Returns the off-box root."""
    local, offbox = tmp_path / "local", tmp_path / "offbox"
    monkeypatch.setenv("RSCHED_BACKUP_LOCAL", str(local))
    monkeypatch.setenv("RSCHED_MIRROR", str(offbox))
    _stamp(local, ago(1))
    _stamp(offbox, ago(days=1))
    _stamp(offbox, ago(2), name=STARTED_STAMP)
    return offbox


@pytest.mark.parametrize(("row", "state"), [
    pytest.param(None, "ok", id="no-row-yet-it-is-still-running"),
    pytest.param({"at": ago(3), "outcome": "complete"}, "ok", id="only-an-earlier-completion"),
    pytest.param({"at": ago(1), "outcome": "failed"}, "stale", id="it-said-it-failed"),
    pytest.param({"at": ago(1), "outcome": "killed"}, "stale", id="it-was-cut-short"),
    pytest.param({"at": ago(1), "outcome": "refused"}, "stale", id="its-target-was-refused"),
    pytest.param({"at": ago(3), "outcome": "failed"}, "ok", id="the-row-of-an-earlier-attempt"),
    pytest.param({"at": ago(2, minutes=1), "outcome": "failed"}, "stale",
                 id="the-far-ends-clock-is-a-minute-ahead"),
    pytest.param({"at": ago(1), "outcome": "complete"}, "ok", id="a-completion-is-no-failure"),
    pytest.param({"at": "yesterday", "outcome": "failed"}, "ok", id="a-row-without-a-moment"),
])
def test_an_attempt_that_recorded_its_own_end_is_stale_at_once(tmp_path, offbox, row, state):
    """A night that failed says so in its own row, and the verdict believes it at once. The run
    behind it is still alive here, in another tier's step or a later attempt."""
    assert offbox.is_dir()
    _stamp(tmp_path / ".control", ago(minutes=1), name=ALIVE_FILE)
    if row is not None:
        _record(tmp_path, [{"tier": "local", "outcome": "failed", "at": ago(1), "elapsed_s": 1},
                           {"tier": "offbox", "elapsed_s": 3600, **row}])
    verdict, detail = backup_state.staleness(NOW, routines_home=tmp_path)
    assert verdict == state, detail
    if state == "stale":
        assert detail.startswith("off-box tier:")
        assert f"ended without a snapshot ({row['outcome']})" in detail
        assert f"the last recorded attempt was {row['outcome']} after 3600s" in detail


def test_the_newest_attempt_of_a_tier_is_the_one_read(tmp_path):
    """The off-box tier fails while the local one completes nightly, so the newest row of the file
    would mostly answer about the wrong tier."""
    _record(tmp_path, [
        {"at": "2026-11-23T01:00:00+01:00", "tier": "offbox", "outcome": "failed",
         "elapsed_s": 14400},
        {"at": "2026-11-23T02:00:00+01:00", "tier": "local", "outcome": "complete",
         "elapsed_s": 62},
    ])
    assert newest_attempt("offbox", tmp_path)["outcome"] == "failed"
    assert newest_attempt("local", tmp_path)["elapsed_s"] == 62


def test_the_torn_line_of_a_killed_backup_is_skipped(tmp_path):
    """A killed backup is exactly when the record is read, and a raise here would stop the daemon's
    tick over a diagnosis."""
    path = tmp_path / ".control" / ATTEMPTS_FILE
    path.parent.mkdir(parents=True)
    path.write_text('{"tier": "offbox", "outcome": "complete", "elapsed_s": 10}\n'
                    '{"tier": "offbox", "outcome": "fail\n', encoding="utf-8")
    row = newest_attempt("offbox", tmp_path)
    assert row is not None
    assert row["outcome"] == "complete"


def test_no_record_at_all_is_no_record_and_not_an_error(tmp_path):
    """Before the first attempt the verdict simply has no clause."""
    assert newest_attempt("offbox", tmp_path) is None
    assert attempt_detail("off-box", tmp_path) == ""


def test_the_clause_names_the_outcome_the_seconds_and_the_reason(tmp_path):
    """What tells a night that missed by a minute from one that missed by three hours is in the
    sentence, and so is the file it came from."""
    _record(tmp_path, [{"at": "2026-11-23T01:00:00+01:00", "tier": "offbox",
                       "outcome": "failed", "elapsed_s": 14400, "note": "rsync exit 30"}])
    clause = attempt_detail("off-box", tmp_path)
    assert "failed" in clause
    assert "14400s" in clause
    assert "rsync exit 30" in clause
    assert ATTEMPTS_FILE in clause


def test_a_completed_attempt_says_what_it_transferred(tmp_path):
    """A slow night with much to move is not a slow night."""
    _record(tmp_path, [{"at": "2026-11-23T04:09:11+01:00", "tier": "offbox",
                       "outcome": "complete", "elapsed_s": 11000, "transferred": "1.70G"}])
    assert "moving 1.70G" in attempt_detail("off-box", tmp_path)


def test_only_a_stale_verdict_carries_the_cost_of_its_last_attempt(tmp_path, monkeypatch):
    """A healthy night has nothing to diagnose. Both tiers are judged and the worst is reported, so
    the clause is the failing tier's own."""
    local, offbox = tmp_path / "local", tmp_path / "offbox"
    monkeypatch.setenv("RSCHED_BACKUP_LOCAL", str(local))
    monkeypatch.setenv("RSCHED_MIRROR", str(offbox))
    _record(tmp_path, [{"tier": "local", "outcome": "complete", "elapsed_s": 62},
                       {"tier": "offbox", "outcome": "failed", "elapsed_s": 14400}])
    _stamp(local, ago(6))
    _stamp(offbox, ago(days=9))
    state, detail = backup_state.staleness(NOW, routines_home=tmp_path)
    assert state == "stale" and detail.startswith("off-box tier:")
    assert "the last recorded attempt was failed after 14400s" in detail
    assert "local tier: ok" in detail
    _stamp(offbox, ago(6))
    state, detail = backup_state.staleness(NOW + timedelta(hours=1), routines_home=tmp_path)
    assert state == "ok"
    assert "last recorded attempt" not in detail


def test_the_record_lives_where_a_run_can_read_it(tmp_path):
    """`.control/` under the routines home is local disk every run may read; the script writes the
    same file the reader opens."""
    assert attempts_path(tmp_path) == tmp_path / ".control" / ATTEMPTS_FILE
    assert "routines/.control/backup-attempts.jsonl" in backup_source()
