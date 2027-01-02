"""The runner's supervision of an engine process: one run per routine, a slot pool that a run
parked on a person leaves, an abort that names exactly one run, and a reap that ends every run
whatever its engine did. The engine is a bash stand-in; the processes are real.
"""

import re

import pytest

import rsched.daemon.runner as runner_mod
from daemon_builders import FINISHES, HOLDS, settled, stub_engine, until
from helpers import abort_live, live, server_config, tmp_server
from rsched.config import RoutineConfig, load_routine
from rsched.core.paths import atomic_write_json, read_json
from rsched.daemon import engine_process
from rsched.daemon.active_runs import ActiveRun
from rsched.daemon.events import EventBus
from rsched.daemon.llm_tasks import TaskCenter
from rsched.daemon.runner import Runner
from rsched.runs.registry import read_run
from rsched.runs.transcript import read_events


def _runner(tmp_path, slots=2) -> Runner:
    return Runner(tmp_server(tmp_path, create=False, max_concurrent_runs=slots), EventBus())


def _cfg(make_routine, slug) -> RoutineConfig:
    cfg, _ = load_routine(make_routine(slug=slug))
    assert cfg is not None
    return cfg


def _started(runner, slug):
    run = live(runner, slug)
    return run is not None and run.proc is not None


async def test_an_engine_that_leaves_no_ending_is_closed_out_as_failed(make_routine, tmp_path,
                                                                       monkeypatch):
    cfg = _cfg(make_routine, "stub")
    stub_engine(monkeypatch, HOLDS)
    runner = _runner(tmp_path)
    run_id = await runner.fire(cfg)
    run_dir = cfg.dir / "runs" / run_id.split(":")[1]
    assert runner.is_active("routines", "stub")
    assert read_json(run_dir / "status.json")["state"] == "queued"
    assert await runner.fire(cfg) is None                # an overrun starts no second run
    (cfg.dir / "release").touch()
    await settled(runner)
    assert not runner.is_active("routines", "stub")
    info = read_run(run_dir, "stub")
    assert info.state == "failed" and "engine exited" in info.summary
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert events[-1]["type"] == "finish"


async def test_a_run_past_the_slot_cap_has_no_process_until_one_ends(make_routine, tmp_path,
                                                                     monkeypatch):
    one, two = _cfg(make_routine, "one"), _cfg(make_routine, "two")
    stub_engine(monkeypatch, HOLDS)
    runner = _runner(tmp_path, slots=1)
    await runner.fire(one)
    await runner.fire(two)
    await until(lambda: _started(runner, "one"))
    assert live(runner, "two").proc is None
    (one.dir / "release").touch()
    await until(lambda: _started(runner, "two"))
    # The slot comes back before the reap that takes the run out of the active map, so the
    # second run can start while the first is still being closed out: what this test is about
    # is the slot, and how long the bookkeeping behind it takes is the filesystem's business.
    await until(lambda: not runner.is_active("routines", "one"))
    (two.dir / "release").touch()
    await settled(runner)


async def test_a_run_parked_on_a_person_gives_its_slot_back(make_routine, tmp_path, monkeypatch):
    asker, worker = _cfg(make_routine, "asker"), _cfg(make_routine, "worker")
    monkeypatch.setattr(runner_mod, "STATUS_POLL_S", 0.01)
    stub_engine(monkeypatch, FINISHES.replace("finished", "waiting_user") + "; " + HOLDS)
    runner = _runner(tmp_path, slots=1)
    await runner.fire(asker)
    await until(lambda: _started(runner, "asker"))
    await runner.fire(worker)
    await until(lambda: _started(runner, "worker"))
    assert runner.is_active("routines", "asker")
    for cfg in (asker, worker):
        (cfg.dir / "release").touch()
    await settled(runner)


async def test_an_abort_ends_the_live_run(make_routine, tmp_path, monkeypatch):
    cfg = _cfg(make_routine, "abortee")
    stub_engine(monkeypatch, "sleep 60")
    runner = _runner(tmp_path)
    await runner.fire(cfg)
    await until(lambda: _started(runner, "abortee"))
    assert await abort_live(runner, "abortee") is True
    await settled(runner)
    assert runner.active == {}
    assert await abort_live(runner, "abortee") is False


async def test_an_abort_while_queued_leaves_the_routine_free_to_run(make_routine, tmp_path,
                                                                    monkeypatch):
    """A queued run has no process to reap, yet its `active` key must go: left behind, it would
    refuse every later run of that routine and hold a restart's drain for ever."""
    holder, queued = _cfg(make_routine, "holder"), _cfg(make_routine, "queued")
    stub_engine(monkeypatch, HOLDS)
    runner = _runner(tmp_path, slots=1)
    await runner.fire(holder)
    await runner.fire(queued)
    await until(lambda: _started(runner, "holder"))
    run = live(runner, "queued")
    assert run.proc is None

    assert await abort_live(runner, "queued") is True
    assert read_run(run.run_dir, "queued").state == "aborted"
    (holder.dir / "release").touch()
    await settled(runner)
    assert runner.active_states() == []
    assert runner.resume_blocker(queued, run.run_ts) is None

    (queued.dir / "release").touch()
    assert await runner.resume(queued, run.run_ts) is not None
    await settled(runner)


async def test_a_refused_resume_names_the_condition_that_blocked_it(make_routine, tmp_path,
                                                                    monkeypatch):
    cfg = _cfg(make_routine, "blocked")
    stub_engine(monkeypatch, HOLDS)
    runner = _runner(tmp_path)
    assert "gone" in runner.resume_blocker(cfg, "20260101-000000")
    await runner.fire(cfg)
    ts = live(runner, "blocked").run_ts
    assert "already active" in runner.resume_blocker(cfg, ts)
    assert await runner.resume(cfg, ts) is None          # resume agrees with its blocker
    (cfg.dir / "release").touch()
    await settled(runner)
    assert runner.resume_blocker(cfg, ts) is None
    runner.draining = True
    assert "draining" in runner.resume_blocker(cfg, ts)


async def test_a_failing_llm_tailer_never_decides_the_runs_outcome(make_routine, tmp_path,
                                                                   monkeypatch):
    """The sidecar tailer only observes: a failure it died of must not be taken for a failed
    launch, which would overwrite an ending the engine wrote."""
    async def dead_tailer(run_dir, on_record):
        raise UnicodeDecodeError("utf-8", b"\xc2", 0, 1, "unexpected end of data")

    monkeypatch.setattr(runner_mod, "tail_llm_sidecar", dead_tailer)
    cfg = _cfg(make_routine, "observed")
    stub_engine(monkeypatch, FINISHES + ' && echo "the reply" > runs/{TS}/result.md')
    bus = EventBus()
    runner = Runner(tmp_server(tmp_path, create=False), bus, TaskCenter(bus))
    run_id = await runner.fire(cfg)
    await settled(runner)
    run_dir = cfg.dir / "runs" / run_id.split(":")[1]
    status = read_json(run_dir / "status.json")
    assert (status["state"], status["outcome"]) == ("finished", "ok")
    assert (run_dir / "result.md").read_text() == "the reply\n"


# ---- which run an abort names ---------------------------------------------------------------


@pytest.fixture
def homes(tmp_path):
    """A runner over three existing homes, and a way to put a queued run in one of them."""
    server = server_config(routines_home=tmp_path / "routines",
                           conversations_home=tmp_path / "conversations",
                           background_home=tmp_path / "background")
    runner = Runner(server, EventBus())

    def queued(home: str, slug: str, ts: str = "20260101-000000") -> ActiveRun:
        run_dir = getattr(server, f"{home}_home") / slug / "runs" / ts
        atomic_write_json(run_dir / "status.json", {"state": "queued"})
        run = ActiveRun(slug=slug, run_id=f"{slug}:{ts}", run_ts=ts, run_dir=run_dir, home=home)
        runner.active[home, slug] = run
        return run
    return runner, queued


async def test_two_homes_may_run_one_slug_and_an_abort_stops_one(homes, monkeypatch):
    """The active map is keyed per home: a routine and a conversation named alike are two runs,
    neither an overrun of the other."""
    runner, _ = homes
    monkeypatch.setattr(runner, "_spawn_supervisor", lambda *a, **k: None)
    ids = {}
    for home in ("routines", "conversations"):
        d = getattr(runner.server, f"{home}_home") / "shared"
        d.mkdir(parents=True)
        ids[home] = await runner.fire(RoutineConfig(slug="shared", dir=d, enabled=True))
    routine, conversation = (runner.active[home, "shared"] for home in ids)
    assert all(ids.values())

    assert await runner.abort(ids["routines"], "routines") is True
    assert routine.cancelled and read_json(routine.run_dir / "status.json")["state"] == "aborted"
    assert not conversation.cancelled
    assert read_json(conversation.run_dir / "status.json")["state"] == "queued"
    assert runner.is_active("conversations", "shared")


async def test_a_run_id_two_homes_answer_to_needs_its_home(homes):
    """The run id alone cannot say which of the two is meant, so nothing is stopped."""
    runner, queued = homes
    runs = [queued("routines", "twin"), queued("background", "twin")]
    assert await runner.abort("twin:20260101-000000") is False
    assert not any(run.cancelled for run in runs)
    assert await runner.abort("twin:20260101-000000", "background") is True
    assert [run.cancelled for run in runs] == [False, True]


async def test_a_stale_run_id_stops_nothing(homes):
    """The run the person was looking at has ended: the one live now is not theirs to stop."""
    runner, queued = homes
    run = queued("routines", "scrape")
    assert await runner.abort("scrape:20251231-235959", "routines") is False
    assert run.cancelled is False
    assert await runner.abort("scrape:20260101-000000", "routines") is True
    assert run.cancelled is True


# ---- the engine's stderr --------------------------------------------------------------------


async def test_the_engines_stderr_is_kept_as_a_bounded_tail(make_routine, tmp_path, monkeypatch):
    """The reap reads the last lines only, so a chatty engine must not grow the daemon by every
    byte it wrote for as long as it ran."""
    seen = []
    real = engine_process.wait_keeping_stderr_tail

    async def keep(proc):
        seen.append(await real(proc))
        return seen[-1]

    monkeypatch.setattr(engine_process, "wait_keeping_stderr_tail", keep)
    monkeypatch.setattr(engine_process, "STDERR_TAIL_BYTES", 64 * 1024)
    stub_engine(monkeypatch, "head -c 1000000 /dev/zero | tr '\\000' x >&2; "
                             "echo 'ERROR the last word' >&2")
    cfg = _cfg(make_routine, "chatty")
    runner = _runner(tmp_path)
    run_id = await runner.fire(cfg)
    await settled(runner)
    [tail] = seen
    assert len(tail) <= 64 * 1024
    assert tail.rstrip().endswith(b"ERROR the last word")
    summary = read_run(cfg.dir / "runs" / run_id.split(":")[1], "chatty").summary
    assert "ERROR the last word" in summary


async def test_a_clean_finish_still_surfaces_what_the_engine_logged(make_routine, tmp_path,
                                                                    monkeypatch, caplog):
    """Nothing else reads the stderr of a run that ended well, and a warning that repeats every
    run would otherwise never be seen."""
    stub_engine(monkeypatch, FINISHES + ' && echo "2026 rsched.util_stats WARNING util-stats '
                                        'snapshot write failed: boom" >&2')
    runner = _runner(tmp_path)
    with caplog.at_level("WARNING", logger="rsched.runner"):
        await runner.fire(_cfg(make_routine, "warner"))
        await settled(runner)
    [line] = [r.getMessage() for r in caplog.records if "finished but logged" in r.getMessage()]
    assert re.search(r"routine=warner .*util-stats snapshot write failed", line)
