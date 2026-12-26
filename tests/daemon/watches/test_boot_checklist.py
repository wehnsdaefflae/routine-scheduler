"""A daemon that has booted runs the deploy checklist on itself, once its own port answers: one row
of the shape the typed command writes, and a health event only when a check failed.
"""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from helpers import health_events, tmp_server
from rsched.daemon import postdeploy, postdeploy_probe
from rsched.daemon.postdeploy import FAIL, PASS, RECORD_FILE, Check
from rsched.daemon.scheduler import Scheduler
from rsched.daemon.watches import boot_checklist
from rsched.web.app import create_app
from servers import make_test_server

STATUS = {"version": "9.9.9", "build": "abc1234", "server_tz": "Europe/Berlin",
          "active_runs": {}, "build_skew": False}


def _checks(verdict=PASS):
    return [Check(name, verdict, f"{name} detail") for name in postdeploy.CHECK_NAMES]


def _record(server):
    path = server.routines_home / RECORD_FILE
    if not path.exists():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def test_a_boot_leaves_a_record_row_with_nobody_typing_anything(tmp_path, monkeypatch):
    server = tmp_server(tmp_path)
    monkeypatch.setattr(postdeploy_probe, "run_checks",
                        lambda srv, url, source, **_: (_checks(), dict(STATUS)))

    checks = boot_checklist.run_now(server)

    assert checks is not None
    rows = _record(server)
    assert len(rows) == 1
    assert rows[0]["trigger"] == "daemon boot"


def test_the_row_is_the_shape_the_typed_command_writes(tmp_path, monkeypatch):
    """Rows of both kinds are compared with each other, so both come from `postdeploy.record_row`."""
    server = tmp_server(tmp_path)
    monkeypatch.setattr(postdeploy_probe, "run_checks",
                        lambda srv, url, source, **_: (_checks(), dict(STATUS)))

    boot_checklist.run_now(server)

    row = _record(server)[0]
    typed = postdeploy.record_row(row["ts"], row["url"], dict(STATUS), _checks())
    assert {k: v for k, v in row.items() if k != "trigger"} == typed


def test_the_checks_are_the_commands_own_and_not_reimplemented(tmp_path, monkeypatch):
    """Two implementations are two checklists that disagree."""
    server = tmp_server(tmp_path)
    seen = {}

    def spy(srv, url, source, **kw):
        seen.update(url=url, source=source, **kw)
        return _checks(), dict(STATUS)

    monkeypatch.setattr(postdeploy_probe, "run_checks", spy)

    boot_checklist.run_now(server)

    assert seen["url"] == f"http://127.0.0.1:{server.port}"
    assert seen["source"] == "daemon boot", "the row says which question it answers"
    assert seen["wait_s"] == 0, "the watcher polls on its own schedule; no second retry inside"


def test_it_waits_for_its_own_port_instead_of_recording_its_own_boot(tmp_path, monkeypatch):
    """Asked too early, it would record a failure about the boot that is still happening."""
    server = tmp_server(tmp_path)
    monkeypatch.setattr(boot_checklist, "RETRY_S", 0.0)
    answers = [(_checks(FAIL), None), (_checks(FAIL), None), (_checks(), dict(STATUS))]
    calls = []

    def answering(srv, url, source, **_):
        calls.append(url)
        return answers[len(calls) - 1]

    monkeypatch.setattr(postdeploy_probe, "run_checks", answering)

    checks = boot_checklist.run_now(server)

    assert len(calls) == 3, "it retried until the port answered"
    assert [c.verdict for c in checks] == [PASS] * len(postdeploy.CHECK_NAMES)
    assert len(_record(server)) == 1, "one row per boot, not one per attempt"


def test_a_port_that_never_answers_is_recorded_rather_than_retried_forever(tmp_path,
                                                                           monkeypatch):
    server = tmp_server(tmp_path)
    monkeypatch.setattr(boot_checklist, "RETRY_S", 0.0)
    monkeypatch.setattr(postdeploy_probe, "run_checks",
                        lambda srv, url, source, **_: ([postdeploy.served_identity(url, None,
                                                                                   source),
                                                   *_checks()[1:]], None))

    boot_checklist.run_now(server)

    rows = _record(server)
    assert len(rows) == 1
    assert rows[0]["verdicts"]["served-identity"] == FAIL


def test_a_failed_check_reaches_a_surface_the_console_reads(tmp_path, monkeypatch):
    """The record itself is a file no console shows."""
    server = tmp_server(tmp_path)
    failing = [Check(postdeploy.CHECK_NAMES[0], PASS, "ok"),
               Check(postdeploy.CHECK_NAMES[1], FAIL, "the daemon serves 0.1.0, checkout 0.2.0"),
               *_checks()[2:]]
    monkeypatch.setattr(postdeploy_probe, "run_checks",
                        lambda srv, url, source, **_: (failing, dict(STATUS)))

    boot_checklist.run_now(server)

    events = health_events(server.routines_home, event="postdeploy_failed")
    assert len(events) == 1
    assert "build-skew" in events[0]["checks"]
    assert "0.2.0" in events[0]["detail"]


def test_a_clean_checklist_files_no_event(tmp_path, monkeypatch):
    server = tmp_server(tmp_path)
    monkeypatch.setattr(postdeploy_probe, "run_checks",
                        lambda srv, url, source, **_: (_checks(), dict(STATUS)))

    boot_checklist.run_now(server)

    assert health_events(server.routines_home, event="postdeploy_failed") == []


def test_a_record_that_cannot_be_written_does_not_take_the_instance_down(tmp_path, monkeypatch):
    """The checks are the product, the record is best-effort."""
    server = tmp_server(tmp_path)
    monkeypatch.setattr(postdeploy_probe, "run_checks",
                        lambda srv, url, source, **_: (_checks(), dict(STATUS)))
    monkeypatch.setattr(boot_checklist, "append_jsonl",
                        lambda path, row: (_ for _ in ()).throw(OSError("read-only fs")))

    assert boot_checklist.run_now(server) is not None


@pytest.mark.parametrize("scheduling", [True, False])
def test_the_checklist_is_launched_from_the_lifespan_and_stopped_with_it(
        tmp_path, monkeypatch, scheduling):
    """A shutdown during its wait leaves no row, and an app that schedules nothing asks nothing:
    the checks read a port only a real daemon listens on."""
    seen: list[str] = []

    async def after_boot(server):
        seen.append(f"started for {server.routines_home.name}")
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            seen.append("cancelled")
            raise

    async def idle(self):
        await asyncio.Event().wait()

    monkeypatch.delenv("RSCHED_NO_SCHEDULER", raising=False)
    monkeypatch.setattr(boot_checklist, "after_boot", after_boot)
    monkeypatch.setattr(Scheduler, "run_forever", idle)
    app = create_app(make_test_server(tmp_path), with_scheduler=scheduling)
    with TestClient(app) as client:
        client.get("/")
        assert seen == (["started for routines"] if scheduling else [])
    assert seen == (["started for routines", "cancelled"] if scheduling else [])
