"""A graceful exit leaves a mark saying it was deliberate, and the boot that reads it re-opens the
runs the restart killed: not a run whose death nobody explains, not one parked on a person, not
past the cap, not under the global pause; and the re-opened leg is told what happened to it.
"""

from __future__ import annotations

import asyncio
import contextlib

import pytest
from fastapi.testclient import TestClient

from helpers import health_events, tmp_server
from rsched.config import load_routine
from rsched.core.paths import atomic_write_json, read_json
from rsched.daemon import restart, runner_reap
from rsched.daemon.events import EventBus
from rsched.daemon.reap import resume
from rsched.daemon.runner import Runner
from rsched.daemon.scheduler import Scheduler
from rsched.runs.registry import read_run, run_index, scan
from rsched.scheduling import pause
from rsched.web.app import create_app
from run_builders import mk_run
from servers import make_test_server

TS = "20260701-070000"


@pytest.fixture
def server(tmp_path):
    return tmp_server(tmp_path, create=False)


def _orphan(make_routine, slug: str, state: str = "running"):
    """A routine with one run the registry reads as alive under a pid that is not."""
    d = make_routine(slug=slug)
    mk_run(d, TS, state, pid=999999)
    return d


# ---- the mark of a deliberate exit --------------------------------------------------------------


def test_an_external_sigterm_leaves_a_mark_the_next_boot_can_read(server):
    """Nothing asked the daemon to restart itself, and the exit still says it was deliberate."""
    assert not restart.shutdown_mark_path(server).exists()
    restart.mark_graceful_exit(server)
    mark = read_json(restart.shutdown_mark_path(server))
    assert mark["reason"] == "external shutdown (SIGTERM)"


def test_a_self_update_restart_keeps_its_more_specific_reason(server):
    """Both reasons are written to one file in the same exit, the general one last, so the general
    one stands down."""
    restart.mark_deliberate_shutdown(server, "self-update restart")
    restart.mark_graceful_exit(server)
    assert read_json(restart.shutdown_mark_path(server))["reason"] == "self-update restart"


def test_the_app_writes_the_mark_when_it_stops_serving_and_not_before(tmp_path):
    """Every graceful shutdown reaches the lifespan's shutdown half, so the mark is written
    there."""
    server = make_test_server(tmp_path)
    mark = restart.shutdown_mark_path(server)
    with TestClient(create_app(server, with_scheduler=False)):
        assert not mark.exists(), "a serving daemon has not exited"
    assert read_json(mark)["reason"] == "external shutdown (SIGTERM)"


# ---- which runs come back -----------------------------------------------------------------------


def test_a_run_a_restart_killed_is_closed_out_and_handed_back_to_be_resumed(make_routine, server):
    _orphan(make_routine, "restarted")
    restart.mark_deliberate_shutdown(server, "external shutdown (SIGTERM)")
    runner = Runner(server, EventBus())
    resumable: list = []
    assert runner_reap.recover_orphans(runner, scan(server), resumable) == 1
    assert [r[1].run_id for r in resumable] == ["restarted:20260701-070000"]


def test_an_unexplained_death_is_never_resumed(make_routine, server):
    """A crash, an OOM or a kill nobody recorded: resuming there would turn a crash loop into a run
    loop."""
    _orphan(make_routine, "crashed")
    runner = Runner(server, EventBus())
    resumable: list = []
    assert runner_reap.recover_orphans(runner, scan(server), resumable) == 1
    assert resumable == []
    assert read_run(server.routines_home / "crashed" / "runs" / TS, "crashed").state == "aborted"


@pytest.mark.parametrize("state", ["waiting_user", "paused"])
def test_a_run_parked_on_a_person_is_not_re_opened(make_routine, state):
    """Its question is durable on the Decisions page; re-entering the wait would ask it twice."""
    d = _orphan(make_routine, f"parked-{state}", state=state)
    run = run_index(d, f"parked-{state}")[0]
    assert "parked" in (resume.restart_resume_blocker(run) or "")


def test_the_resume_is_capped_so_a_boot_loop_cannot_storm(make_routine):
    """The count lives in the run directory, so a daemon that boot-loops reads it back."""
    d = _orphan(make_routine, "looped")
    run = run_index(d, "looped")[0]
    assert resume.restart_resume_blocker(run) is None
    atomic_write_json(run.dir / "restart-resume.json",
                      {"resumes": resume.RESTART_RESUMES})
    assert "already re-opened" in (resume.restart_resume_blocker(run) or "")


# ---- what a re-opened run is told ---------------------------------------------------------------


async def test_resume_asks_the_runner_and_leaves_the_leg_a_note(make_routine, server):
    """A leg that continues as if nothing happened spends its turns finding out that the daemon went
    down. This run had no children, so the note says nothing about any."""
    d = _orphan(make_routine, "noted")
    cfg, _ = load_routine(d)
    runner = Runner(server, EventBus())
    run = run_index(d, "noted")[0]
    asked: list = []

    async def _resume(c, ts, **kw):
        asked.append((c.slug, ts, kw.get("reason")))
        return f"{c.slug}:{ts}"
    runner.resume = _resume          # type: ignore[method-assign]
    assert resume.resume_after_restart(runner, cfg, run, "daemon restart (deploy)")
    await asyncio.sleep(0)
    assert asked == [("noted", "20260701-070000", "restart-resume")]
    notes = [p.read_text(encoding="utf-8") for p in (d / "inbox").glob("msg-*.json")]
    assert len(notes) == 1 and "AUTOMATIC RECOVERY" in notes[0]
    assert "did not survive" not in notes[0]
    assert "Re-read the transcript" in notes[0]
    assert read_json(run.dir / "restart-resume.json")["resumes"] == 1


async def test_a_refused_re_open_is_logged_with_its_own_reason(make_routine, server, caplog):
    """The runner refuses for more than one reason, and an operator who is told of another run looks
    for one that is not there while the machine is what is missing."""
    d = _orphan(make_routine, "isolated")
    path = d / "routine.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "isolation: vm\n", encoding="utf-8")
    cfg, _ = load_routine(d)
    runner = Runner(server, EventBus())
    assert resume.resume_after_restart(runner, cfg, run_index(d, "isolated")[0], "daemon restart")
    resume.resume_for_stranded(runner, cfg)
    for _ in range(3):
        await asyncio.sleep(0)
    said = [r.getMessage() for r in caplog.records if "could not resume" in r.getMessage()
            or "could not be resumed" in r.getMessage()]
    assert len(said) == 2 and all("`isolation: vm`" in line for line in said)


async def test_a_global_pause_holds_the_restart_resume(make_routine, server):
    d = _orphan(make_routine, "held")
    cfg, _ = load_routine(d)
    atomic_write_json(pause.sentinel_path(server), {"ts": "now"})
    runner = Runner(server, EventBus())
    run = run_index(d, "held")[0]
    runner.resume = lambda *a, **kw: pytest.fail("a paused instance must start nothing")  # type: ignore[method-assign]
    assert not resume.resume_after_restart(runner, cfg, run, "daemon restart")
    assert not list((d / "inbox").glob("msg-*.json"))


@pytest.mark.parametrize("refuses", ["the note", "the leg"])
async def test_one_run_that_cannot_be_resumed_does_not_strand_the_next(make_routine, server,
                                                                       monkeypatch, refuses):
    """Whether its directory refuses the recovery note or its new leg cannot start."""
    rows = []
    for slug in ("first", "second"):
        d = _orphan(make_routine, slug)
        cfg, _ = load_routine(d)
        rows.append((cfg, run_index(d, slug)[0], "daemon restart"))
    runner = Runner(server, EventBus())
    calls: list = []
    file_message = resume.file_message

    def _note(routine_dir, *a, **kw):
        if refuses == "the note" and routine_dir.name == "first":
            raise OSError("run dir refuses the write")
        return file_message(routine_dir, *a, **kw)

    async def _resume(c, ts, **kw):
        calls.append(c.slug)
        if c.slug == "first":
            raise OSError("run dir refuses the write")
    monkeypatch.setattr(resume, "file_message", _note)
    runner.resume = _resume          # type: ignore[method-assign]
    assert resume.resume_all(runner, rows) == (1 if refuses == "the note" else 2)
    await asyncio.sleep(0)
    assert calls == (["second"] if refuses == "the note" else ["first", "second"])


async def test_the_boot_re_opens_what_the_restart_killed(make_routine, server, monkeypatch):
    """Mark, orphan, boot: the run comes back, and its death is filed with its cause."""
    _orphan(make_routine, "booted")
    restart.mark_deliberate_shutdown(server, "external shutdown (SIGTERM)")
    scheduler = Scheduler(server, Runner(server, EventBus()), EventBus())
    woken: list = []
    monkeypatch.setattr(resume, "resume_all",
                        lambda runner, rows: woken.extend(r[1].run_id for r in rows))
    reached = asyncio.Event()

    async def _stop_here():
        reached.set()
        await asyncio.Future()
    monkeypatch.setattr(scheduler.detached, "reconcile", _stop_here)
    task = asyncio.create_task(scheduler.run_forever())
    try:
        await asyncio.wait_for(reached.wait(), timeout=5)
        assert woken == ["booted:20260701-070000"]
        assert health_events(server.routines_home, routine="booted")[0]["cause"] \
            == "daemon_restart"
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
