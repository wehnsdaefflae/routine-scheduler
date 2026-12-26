"""What the gate's answer does to a fire: "skip" ends it before an engine is started, "run" starts
one, and a fire that is not the schedule's, or that finds something waiting for the routine, is
never held up by the checks. Each case fires the real runner, with the real gate process.
"""

from __future__ import annotations

import asyncio

import pytest

from gate_admission import earlier, fake_engine, finish, ok_run, script, skip_body, use
from rsched.core.paths import atomic_write_json, read_json
from rsched.daemon import engine_process, runner_reap
from rsched.daemon import runner as runner_mod
from rsched.daemon.reap import resume
from rsched.fleet import jobs, sharedstores
from rsched.scheduling.gates import admission

QUIET = {"kind": "max_quiet", "days": 30}


@pytest.fixture
def no_engine(monkeypatch):
    """An engine command built here is a fire that should have been skipped."""
    monkeypatch.setattr(engine_process, "engine_cmd", lambda *a, **k: pytest.fail("engine boot"))


# ---- skip -----------------------------------------------------------------------------------


@pytest.mark.usefixtures("no_engine")
async def test_a_skipped_fire_starts_no_engine_and_is_not_woken_again(setup_gate, monkeypatch):
    """Nor does the reap's stranded-message wake undo the skip the moment it is recorded."""
    cfg, _, runner = setup_gate
    script(cfg, skip_body())
    monkeypatch.setattr(runner_reap, "stranded_input", lambda *_: True)
    monkeypatch.setattr(resume, "resume_for_stranded", lambda *_: pytest.fail("skip resumed"))
    rid, run, st = await finish(runner, cfg)
    assert st["run_id"] == rid and st["state"] == "finished" and st["outcome"] == "skipped"
    assert st["usage"] == {"in": 0, "out": 0} and st["turn"] == 0
    assert "no new work" in (run.run_dir / "result.md").read_text()
    assert read_json(run.run_dir / "gate.json")["decision"] == "skip"


@pytest.mark.slow     # waits for two whole fires, each gate a jailed process
async def test_a_fire_in_the_same_second_as_a_skip_gets_its_own_run_dir(setup_gate, monkeypatch):
    """A skip ends in milliseconds, so the next fire can land in its second: sharing
    `runs/<ts>` it would overwrite the skip's records."""
    cfg, _, runner = setup_gate
    use(cfg, QUIET)
    ok_run(cfg, earlier())
    # both fires read the clock inside one second; the claim's retry reads the next one
    stamps = iter(["20990101-000000", "20990101-000000", "20990101-000001"])
    monkeypatch.setattr(runner_mod, "make_run_ts", lambda now=None: next(stamps))
    rid1, run1, _ = await finish(runner, cfg)
    rid2, run2, _ = await finish(runner, cfg)
    assert rid1 != rid2 and run2.run_dir.name == "20990101-000001"
    assert read_json(run1.run_dir / "status.json")["run_id"] == rid1   # not overwritten


@pytest.mark.usefixtures("no_engine")
async def test_a_config_edit_after_an_ok_run_leaves_the_checks_to_decide(setup_gate):
    cfg, _, runner = setup_gate
    use(cfg, QUIET)
    ok_run(cfg, earlier())
    (cfg.dir / "routine.yaml").write_text("run_gate: {enabled: true}\n")
    _, run, st = await finish(runner, cfg)
    assert st["outcome"] == "skipped"
    gate = read_json(run.run_dir / "gate.json")
    assert gate["decision"] == "skip" and gate["checks"][0]["kind"] == "max_quiet"


@pytest.mark.usefixtures("no_engine")
async def test_a_closure_alone_admits_no_fire(setup_gate):
    """A `closes: true` reply asks nothing of the routine: it waits for the next admitted run."""
    cfg, _, runner = setup_gate
    use(cfg, QUIET)
    ok_run(cfg, earlier())
    (cfg.dir / "inbox").mkdir()
    closure = cfg.dir / "inbox" / "msg-rep-R9.json"
    atomic_write_json(closure, {"text": "settled", "via": "report", "closes": True})
    _, _, st = await finish(runner, cfg)
    assert st["outcome"] == "skipped" and closure.exists()


# ---- run ------------------------------------------------------------------------------------


async def test_checks_and_a_script_must_both_agree_to_skip(setup_gate, monkeypatch):
    cfg, _, runner = setup_gate
    use(cfg, {"kind": "max_quiet", "days": 30}, {"kind": "script"})
    ok_run(cfg, earlier())
    script(cfg, skip_body().replace("skip", "run"))
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg)
    assert marker.exists()
    kinds = [c["kind"] for c in read_json(run.run_dir / "gate.json")["checks"]]
    assert kinds == ["max_quiet", "script"]


async def test_the_checks_fingerprints_are_kept_for_the_next_fire(setup_gate, monkeypatch):
    cfg, _, runner = setup_gate
    feed = cfg.dir / "state" / "feed.xml"
    feed.parent.mkdir()
    feed.write_text("<rss><item><guid>a</guid></item></rss>")
    use(cfg, {"kind": "url_changed", "url": feed.as_uri(), "select": "feed", "id": "feed"})
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg)
    assert marker.exists()                               # no earlier ok run to compare with
    gate = read_json(run.run_dir / "gate.json")
    assert gate["decision"] == "run" and set(gate["fingerprints"]) == {"feed"}


async def test_a_partial_last_run_admits_without_asking_the_checks(setup_gate, monkeypatch):
    cfg, _, runner = setup_gate
    use(cfg, {"kind": "max_quiet", "days": 30})
    rd = cfg.dir / "runs" / "20260101-000000"
    rd.mkdir(parents=True)
    atomic_write_json(rd / "status.json", {"run_id": f"{cfg.slug}:20260101-000000",
                                           "state": "finished", "outcome": "partial"})
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg)
    assert marker.exists()
    assert "left work behind" in read_json(run.run_dir / "gate.json")["reason"]


@pytest.mark.parametrize("reason", ["manual", "resume", "trigger", "schedule_once"])
async def test_only_a_scheduled_fire_is_gated(setup_gate, monkeypatch, reason):
    cfg, _, runner = setup_gate                          # its gate's script does not even exist
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg, reason)
    assert marker.exists()
    assert read_json(run.run_dir / "gate.json")["decision"] == "bypass"


# ---- something waiting for the routine --------------------------------------------------------


def _inbox(cfg, _server):
    atomic_write_json(cfg.dir / "inbox" / "msg-rep-R1.json", {})


def _answer(cfg, _server):
    atomic_write_json(cfg.dir / "inbox" / "answer-q-1.json", {"qid": "q-1", "text": "yes"})
    atomic_write_json(cfg.dir / "questions" / "pending" / "q-1.json", {"question": "may I?"})


def _note(cfg, server):
    """From a routine sharing one of its stores: it is delivered at the next boot."""
    store = sharedstores.stores_home(server.routines_home) / "grp-team"
    cfg.fs_write_roots = [str(store)]
    atomic_write_json(sharedstores.notes_dir(store, cfg.slug) / "note-1.json",
                      {"from": "sibling", "ts": "t", "text": "staged"})


@pytest.mark.parametrize(("arrives", "says"), [
    (_inbox, "pending inbox"), (_answer, "an answer to one of its questions"),
    (_note, "a note from a routine sharing one of its stores")])
async def test_what_waits_for_the_routine_admits_a_fire_its_checks_would_skip(
        setup_gate, monkeypatch, arrives, says):
    cfg, server, runner = setup_gate
    use(cfg, QUIET)
    ok_run(cfg, earlier())
    arrives(cfg, server)
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg)
    assert marker.exists()
    assert says in read_json(run.run_dir / "gate.json")["reason"]


async def test_a_message_that_arrives_while_the_gate_decides_overrides_its_skip(setup_gate,
                                                                              monkeypatch):
    cfg, _, runner = setup_gate
    script(cfg, 'from pathlib import Path\nPath("inbox").mkdir()\n'
                'Path("inbox/msg-rep-R1.json").write_text("{}")\n' + skip_body())
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg)
    assert marker.exists() and (cfg.dir / "inbox/msg-rep-R1.json").exists()
    assert read_json(run.run_dir / "gate.json")["reason"] == "inbox arrived during gate"


async def test_a_routine_that_keeps_jobs_has_its_checks_answered_behind_a_builtin_reason(
        setup_gate, monkeypatch):
    """Its run needs to know WHICH jobs have work, so the checks are asked although the message in
    the inbox has already decided."""
    cfg, _, runner = setup_gate
    cfg.capabilities = {"jobs": "on"}
    use(cfg, {"kind": "state", "file": "state/nothing.json", "key": "rows", "id": "quiet",
              "job": "alpha"})
    ok_run(cfg, earlier())
    (cfg.dir / "state").mkdir(exist_ok=True)
    jobs.save(cfg.dir, {"version": 1, "deleted": [], "run": {}, "jobs": [
        {"id": "alpha", "title": "a", "brief": "b", "state": "active",
         "wake": "2099-01-01"}]})
    (cfg.dir / "inbox").mkdir()
    atomic_write_json(cfg.dir / "inbox" / "msg-1.json", {"text": "hello", "via": "web"})
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg)
    assert marker.exists()
    gate = read_json(run.run_dir / "gate.json")
    assert gate["decision"] == "run" and gate["reason"].startswith("pending inbox")
    assert [(c["id"], c["work"]) for c in gate["checks"]] == [("quiet", False)]


async def test_a_job_due_by_its_own_clock_admits_a_fire_its_checks_would_skip(
        setup_gate, monkeypatch):
    cfg, _, runner = setup_gate
    cfg.capabilities = {"jobs": "on"}
    use(cfg, {"kind": "max_quiet", "days": 30})
    ok_run(cfg, earlier())
    (cfg.dir / "state").mkdir(exist_ok=True)
    jobs.save(cfg.dir, {"version": 1, "deleted": [], "run": {}, "jobs": [
        {"id": "alpha", "title": "a", "brief": "b", "state": "active",
         "carry": "deferred by gate-test:1: waits"}]})
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg)
    assert marker.exists()
    gate = read_json(run.run_dir / "gate.json")
    assert gate["decision"] == "run" and "due by their own clock: alpha" in gate["reason"]
    assert gate["checks"][0]["kind"] == "max_quiet"     # still answered, for the job ledger


# ---- the slot, and a resume -------------------------------------------------------------------


async def test_the_gate_waits_for_a_free_slot_like_the_run_it_decides(setup_gate, monkeypatch):
    cfg, _, runner = setup_gate
    asked = []

    async def admit(*_args, **_kw):
        asked.append(1)
        return False
    monkeypatch.setattr(admission, "admit", admit)
    runner.semaphore = asyncio.Semaphore(0)
    await runner.fire(cfg)
    for _ in range(5):
        await asyncio.sleep(0)
    assert asked == []
    runner.semaphore.release()
    await asyncio.gather(*runner._supervisors)
    assert asked == [1]


async def test_a_resume_keeps_the_admission_record(setup_gate):
    cfg, _, runner = setup_gate
    run = type("R", (), {"user_cancel": False, "cancelled": False, "run_id": "x:1",
                         "run_dir": cfg.dir})()
    atomic_write_json(cfg.dir / "gate.json", {"decision": "run", "reason": "lane fire"})
    assert await admission.admit(run, cfg, runner.server, "schedule", resume=True)
    assert read_json(cfg.dir / "gate.json")["reason"] == "lane fire"
