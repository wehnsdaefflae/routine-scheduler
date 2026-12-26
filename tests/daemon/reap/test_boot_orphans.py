"""A boot closes out every run the last daemon left claiming to be alive, with the cause the
shutdown mark states or an honest `unknown`; the mark describes one exit and never outlives the
boot after it; and a boot that reaped anything files one countable event.
"""

import datetime as dt

import pytest
import yaml

from helpers import health_events, tmp_server
from rsched.daemon import restart, runner_reap
from rsched.daemon.events import EventBus
from rsched.daemon.reap import boot_event, resume
from rsched.daemon.runner import Runner
from rsched.daemon.scheduler import Scheduler
from rsched.runs.registry import read_run, scan
from run_builders import mk_run
from servers import make_test_server

TS = "20260701-070000"
DEAD_PID = 999999


@pytest.fixture
def server(tmp_path):
    return tmp_server(tmp_path, create=False)


def _orphan(routine_dir):
    return mk_run(routine_dir, TS, "running", pid=DEAD_PID)


def _reap(server, catalog=None):
    return runner_reap.recover_orphans(Runner(server, EventBus()),
                                       scan(server) if catalog is None else catalog)


def test_an_orphan_nothing_explains_is_aborted_with_an_unknown_cause(make_routine, server):
    """`aborted`, since nothing about the routine failed; and no restart is named, because a
    symptom stated as a cause sends the reader after the wrong thing. There is no process left
    to report on, so the event's process fields are absent rather than null."""
    run_dir = _orphan(make_routine(slug="orphan"))
    assert _reap(server) == 1
    info = read_run(run_dir, "orphan")
    assert info.state == "aborted" and "orphaned" in info.summary
    assert "daemon restart" not in info.summary
    [event] = health_events(server.routines_home, routine="orphan")
    assert (event["event"], event["cause"]) == ("orphaned_run", "unknown")
    assert "rc" not in event and "vm_hwm_kb" not in event


def test_a_deliberate_shutdown_names_itself_and_its_mark_is_used_once(make_routine, server):
    """A crash after this boot must not inherit the mark and read as a restart."""
    run_dir = _orphan(make_routine(slug="marked"))
    restart.mark_deliberate_shutdown(server, "self-update restart")
    assert _reap(server) == 1
    assert "daemon restart" in read_run(run_dir, "marked").summary
    [event] = health_events(server.routines_home, routine="marked")
    assert event["cause"] == "daemon_restart"
    assert not restart.shutdown_mark_path(server).exists()
    restart.clear_shutdown_mark(server.routines_home)       # the boot's own expiry finds nothing


def test_a_pass_that_finds_no_orphan_leaves_the_mark_for_one_that_does(make_routine, server):
    _orphan(make_routine(slug="later"))
    restart.mark_deliberate_shutdown(server, "self-update restart")
    assert _reap(server, {}) == 0
    assert _reap(server) == 1
    assert [e["cause"] for e in health_events(server.routines_home)] == ["daemon_restart"]


async def test_the_boot_after_a_clean_drain_expires_its_mark(make_routine, server):
    """A clean drain orphans nothing, so no reap consumes its mark: left there, the next crash
    would read as that restart."""
    make_routine(slug="quiet")
    restart.mark_deliberate_shutdown(server, "self-update restart")
    await Scheduler(server, Runner(server, EventBus()), EventBus())._boot()
    assert not restart.shutdown_mark_path(server).exists()
    assert health_events(server.routines_home, event="boot_reaped") == []


def test_one_orphan_that_cannot_be_closed_does_not_strand_the_rest(make_routine, server,
                                                                   monkeypatch):
    for slug in ("a-stuck", "b-other"):
        _orphan(make_routine(slug=slug))
    real = runner_reap.close_out

    def refuses_one(home, run_dir, run_id, message, **facts):
        if run_id.startswith("a-stuck:"):
            raise OSError(13, "Permission denied")
        return real(home, run_dir, run_id, message, **facts)

    monkeypatch.setattr(runner_reap, "close_out", refuses_one)
    assert _reap(server) == 1
    other = server.routines_home / "b-other" / "runs" / TS
    assert read_run(other, "b-other").state == "aborted"


async def test_one_boot_attributes_the_orphans_of_all_three_homes(tmp_path, monkeypatch):
    """One mark, read once, for three runs that share a slug and a timestamp across the homes;
    every one is handed to the re-open, and the boot's event carries both counts and the mark's
    own reason, which it must read before the mark is gone."""
    server = make_test_server(tmp_path)
    homes = (server.routines_home, server.conversations_home, server.background_home)
    for home in homes:
        d = home / "same-slug"
        d.mkdir(parents=True)
        (d / "main.md").write_text("# Test recipe\n", encoding="utf-8")
        (d / "routine.yaml").write_text(yaml.safe_dump(
            {"slug": "same-slug", "description": "Recovery test", "schedule": {"cron": ""}}),
            encoding="utf-8")
        _orphan(d)
    restart.mark_deliberate_shutdown(server, "external shutdown (SIGTERM)")
    reopened = []
    monkeypatch.setattr(resume, "resume_all",
                        lambda runner, rows: reopened.extend(row.run.dir for row in rows) or 2)
    await Scheduler(server, Runner(server, EventBus()), EventBus())._boot()
    run_dirs = [home / "same-slug" / "runs" / TS for home in homes]
    assert all("daemon restart" in (d / "result.md").read_text() for d in run_dirs)
    assert sorted(reopened) == sorted(run_dirs)
    assert not restart.shutdown_mark_path(server).exists()
    [event] = health_events(server.routines_home, event="boot_reaped")
    assert (event["orphans"], event["resumed"]) == (3, 2)
    assert "daemon restart (external shutdown (SIGTERM) at " in event["detail"]
    dt.datetime.fromisoformat(event["pid1_started"])     # what tells a recreate from a crash


def test_the_boot_event_never_raises_into_the_boot(tmp_path, monkeypatch, caplog):
    """A host in trouble at boot is exactly when orphans exist: a diagnostic may not be why the
    daemon does not come up."""
    def unreadable():
        raise OSError("procfs is gone")
    monkeypatch.setattr(boot_event.orphan_cause, "pid1_started", unreadable)
    boot_event.log_boot_reap(tmp_path, orphans=2, resumed=0, why="x")
    assert "could not be filed" in caplog.text
