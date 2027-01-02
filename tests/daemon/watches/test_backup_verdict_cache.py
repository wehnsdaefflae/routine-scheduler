"""The console answers from the backup verdict the watch KEEPS, never from the share, whose read can
hang; and a verdict that is missing, too old or lost to a failed check is unknown, not fresh.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from helpers import health_events, tmp_server
from rsched.core import memo
from rsched.core.paths import append_jsonl
from rsched.daemon.watches import backup, cadence
from rsched.health.stream import HEALTH_EVENTS_FILE
from rsched.readmodels import backup_state
from rsched.readmodels.health.conditions import checker
from servers import authed_client, make_test_server


def _stamp(root, when):
    root.mkdir(parents=True, exist_ok=True)
    (root / backup_state.COMPLETED_STAMP).write_text(f"{when.isoformat()}\n", encoding="utf-8")
    return root


def _single_root(monkeypatch, root):
    monkeypatch.setattr(backup_state, "backup_tiers", lambda env=None: [("local", root)])


def _holds(server, watch):
    upkeep = SimpleNamespace(backup=watch)
    return checker(SimpleNamespace(server=server, scheduler=SimpleNamespace(upkeep=upkeep)))


@pytest.mark.parametrize(("age_days", "holds"), [(0, False), (19, True)])
async def test_the_checker_answers_from_the_kept_verdict(tmp_path, monkeypatch, age_days, holds):
    server = tmp_server(tmp_path)
    _single_root(monkeypatch, _stamp(tmp_path / "share", datetime.now(UTC)
                                     - timedelta(days=age_days)))
    watch = backup.BackupWatch(server)
    await watch.check()
    assert _holds(server, watch)("backup_stale", "") is holds


async def test_the_request_path_never_reads_the_share(tmp_path, monkeypatch):
    server = tmp_server(tmp_path)
    _single_root(monkeypatch, _stamp(tmp_path / "share", datetime.now(UTC)))
    watch = backup.BackupWatch(server)
    await watch.check()

    def no_read(*_a, **_kw):
        raise AssertionError("the request path read the backup share")

    monkeypatch.setattr(backup_state, "staleness", no_read)
    monkeypatch.setattr(backup_state, "newest_stamp", no_read)
    assert _holds(server, watch)("backup_stale", "") is False


def test_the_route_never_reads_the_share(tmp_path, monkeypatch):
    """The endpoint end to end: a stale-backup row is served without one stamp read."""
    server = make_test_server(tmp_path)
    (server.routines_home / ".control").mkdir(parents=True, exist_ok=True)
    append_jsonl(server.routines_home / ".control" / HEALTH_EVENTS_FILE,
                 {"event": "backup_stale", "routine": "", "run_id": "",
                  "ts": datetime.now(UTC).isoformat(), "detail": "x"})
    memo.reset()

    def no_read(*_a, **_kw):
        raise AssertionError("the request path read the backup share")

    monkeypatch.setattr(backup_state, "staleness", no_read)
    monkeypatch.setattr(backup_state, "newest_stamp", no_read)
    with authed_client(server) as client:
        r = client.get("/api/health/blocked")
    assert r.status_code == 200
    [row] = r.json()["rows"]
    assert row["event"] == "backup_stale"
    assert not row.get("resolved"), "no scheduler, no verdict: unknown keeps the row counting"


def test_no_verdict_yet_is_unknown_not_fresh(tmp_path):
    server = tmp_server(tmp_path)
    watch = backup.BackupWatch(server)
    assert watch.current() is None
    assert _holds(server, watch)("backup_stale", "") is None
    assert checker(SimpleNamespace(server=server))("backup_stale", "") is None   # no scheduler


async def test_an_old_verdict_ages_out_to_unknown(tmp_path, monkeypatch):
    """A wedged share holds the check's thread, and no second one is started, so the last verdict
    is never refreshed."""
    server = tmp_server(tmp_path)
    _single_root(monkeypatch, _stamp(tmp_path / "share", datetime.now(UTC)))
    watch = backup.BackupWatch(server)
    await watch.check()
    assert watch.current() is not None
    assert watch.current()[0] == "ok"

    later = backup.monotonic() + backup.VERDICT_MAX_AGE_S + 1
    monkeypatch.setattr(backup, "monotonic", lambda: later)
    assert watch.current() is None
    assert _holds(server, watch)("backup_stale", "") is None


async def test_a_check_that_raised_clears_the_verdict(tmp_path, monkeypatch):
    server = tmp_server(tmp_path)
    _single_root(monkeypatch, _stamp(tmp_path / "share", datetime.now(UTC)))
    watch = backup.BackupWatch(server)
    await watch.check()
    assert watch.current() is not None

    def boom(**_kw):
        raise OSError("the share wedged")

    monkeypatch.setattr(backup_state, "staleness", boom)
    await watch.check()
    assert watch.current() is None, "a failed check must not leave the last `ok` standing"


async def test_the_stamps_are_read_off_the_event_loop(tmp_path, monkeypatch):
    """A read of a network mount can hang, and on the loop it would hold every request and fire."""
    server = tmp_server(tmp_path)
    seen: list[threading.Thread] = []

    def record(**_kw):
        seen.append(threading.current_thread())
        return backup_state.Verdict("ok", "fresh")

    monkeypatch.setattr(backup_state, "staleness", record)
    await backup.BackupWatch(server).check()
    assert seen and seen[0] is not threading.main_thread()


async def test_the_tick_checks_once_per_interval(tmp_path, monkeypatch):
    server = tmp_server(tmp_path)
    calls: list[int] = []

    def count(**_kw):
        calls.append(1)
        return backup_state.Verdict("ok", "fresh")

    monkeypatch.setattr(backup_state, "staleness", count)
    watch = backup.BackupWatch(server)
    for _ in range(5):
        await watch.tick()
    assert len(calls) == 1

    later = cadence.monotonic() + backup.CHECK_EVERY_S + 1
    monkeypatch.setattr(cadence, "monotonic", lambda: later)
    await watch.tick()
    assert len(calls) == 2


def test_a_verdict_is_served_well_inside_its_age_bound():
    """The bound must outlast several checks, or one slow read would flicker the badge."""
    assert backup.VERDICT_MAX_AGE_S >= 3 * backup.CHECK_EVERY_S


async def test_the_filed_event_names_the_last_attempt_from_the_servers_own_home(tmp_path,
                                                                               monkeypatch):
    """The attempts record lies under the CONFIGURED routines home, wherever that is."""
    server = tmp_server(tmp_path)
    old = _stamp(tmp_path / "local", datetime.now(UTC) - timedelta(days=9))
    monkeypatch.setattr(backup_state, "backup_tiers",
                        lambda env=None: [("local", old), ("off-box", tmp_path / "gone")])
    append_jsonl(server.routines_home / ".control" / backup_state.ATTEMPTS_FILE,
                 {"tier": "local", "outcome": "killed", "elapsed_s": 21600})
    await backup.BackupWatch(server).check()
    [event] = health_events(server.routines_home, event="backup_stale")
    assert "the last recorded attempt was killed after 21600s" in event["detail"]
