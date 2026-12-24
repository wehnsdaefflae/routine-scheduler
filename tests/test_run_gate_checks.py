"""Declarative checks through the real admission path: jail, baseline, fingerprints."""
import pytest

from gate_admission import earlier, fake_engine, finish, ok_run, script, skip_body, use
from rsched.core.paths import atomic_write_json, read_json
from rsched.daemon import runner_state


async def test_a_quiet_backstop_skips_after_a_fresh_ok_run(setup_gate, monkeypatch):
    cfg, _, runner = setup_gate
    use(cfg, {"kind": "max_quiet", "days": 30})
    ok_run(cfg, earlier())
    monkeypatch.setattr(runner_state, "engine_cmd", lambda *a, **k: pytest.fail("engine boot"))
    _, run, st = await finish(runner, cfg)
    assert st["outcome"] == "skipped"
    gate = read_json(run.run_dir / "gate.json")
    assert gate["decision"] == "skip" and gate["checks"][0]["kind"] == "max_quiet"


async def test_no_baseline_admits(setup_gate, monkeypatch):
    cfg, _, runner = setup_gate
    use(cfg, {"kind": "max_quiet", "days": 30})
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg)
    assert marker.exists()
    assert read_json(run.run_dir / "gate.json")["decision"] == "run"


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


async def test_fingerprints_are_recorded_for_the_next_fire(setup_gate, monkeypatch):
    cfg, _, runner = setup_gate
    feed = cfg.dir / "state" / "feed.xml"
    feed.parent.mkdir()
    feed.write_text("<rss><item><guid>a</guid></item></rss>")
    use(cfg, {"kind": "url_changed", "url": feed.as_uri(), "select": "feed", "id": "feed"})
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg)
    assert marker.exists()
    prints = read_json(run.run_dir / "gate.json")["fingerprints"]
    assert set(prints) == {"feed"}


async def test_a_check_outside_the_roots_fails_closed(setup_gate, tmp_path):
    cfg, _, runner = setup_gate
    use(cfg, {"kind": "files_changed", "paths": [str(tmp_path / "elsewhere")]})
    (tmp_path / "elsewhere").mkdir()
    ok_run(cfg, earlier())
    _, run, st = await finish(runner, cfg)
    assert st["state"] == "failed"
    assert "outside this routine's filesystem roots" in (
        run.run_dir / "gate-stderr.txt").read_text()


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


def test_the_vocabulary_endpoint_serves_the_kit(api_client):
    c, _ = api_client
    kinds = c.get("/api/gate/kinds").json()["kinds"]
    assert set(kinds) == set(__import__("rsched.scheduling.gates.kit", fromlist=["KINDS"]).KINDS)
    assert kinds["max_quiet"]["params"]["days"]["required"] is True


def test_testing_the_gate_reports_without_running(api_client, make_routine):
    c, tmp = api_client
    make_routine("tested")
    out = c.post("/api/routines/tested/gate/test",
                 json={"run_gate": {"checks": [{"kind": "max_quiet", "days": 5}]}}).json()
    assert out["decision"] == "run"                      # no ok run yet: nothing to compare
    assert out["checks"][0]["kind"] == "max_quiet"
    assert not (tmp / "routines/tested/runs").exists()   # a test is never a run


async def test_a_waiting_answer_is_work_for_a_scheduled_fire(setup_gate, monkeypatch):
    cfg, _, runner = setup_gate
    use(cfg, {"kind": "max_quiet", "days": 30})
    ok_run(cfg, earlier())
    (cfg.dir / "inbox").mkdir()
    (cfg.dir / "questions" / "pending").mkdir(parents=True)
    atomic_write_json(cfg.dir / "inbox" / "answer-q-20260929-1.json",
                      {"qid": "q-20260929-1", "text": "yes"})
    atomic_write_json(cfg.dir / "questions" / "pending" / "q-20260929-1.json",
                      {"question": "may I?"})
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg)
    assert marker.exists()
    assert "answer" in read_json(run.run_dir / "gate.json")["reason"]


async def test_a_resume_keeps_the_admission_record(setup_gate, monkeypatch):
    from rsched.scheduling.gates import run_gate
    cfg, _, runner = setup_gate
    run = type("R", (), {"user_cancel": False, "cancelled": False, "run_id": "x:1",
                         "run_dir": cfg.dir})()
    atomic_write_json(cfg.dir / "gate.json", {"decision": "run", "reason": "lane fire"})
    assert await run_gate.admit(run, cfg, runner.server, "schedule", resume=True)
    assert read_json(cfg.dir / "gate.json")["reason"] == "lane fire"


async def test_a_note_waiting_in_a_shared_store_admits_the_fire(setup_gate, monkeypatch):
    """A teammate's note is delivered at the next boot, so a gate that skipped would hold the
    hand-off until something else admitted a run."""
    from rsched.fleet import sharedstores
    cfg, _, runner = setup_gate
    use(cfg, {"kind": "max_quiet", "days": 30})
    ok_run(cfg, earlier())
    store = sharedstores.stores_home(runner.server.routines_home) / "grp-team"
    notes = sharedstores.notes_dir(store, cfg.slug)
    notes.mkdir(parents=True)
    cfg.fs_write_roots = [str(store)]
    atomic_write_json(notes / "note-1.json", {"from": "sibling", "ts": "t", "text": "staged"})
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg)
    assert marker.exists()
    assert "note" in read_json(run.run_dir / "gate.json")["reason"]


def test_a_stray_answer_whose_question_is_gone_is_not_work(tmp_path):
    from rsched.scheduling.gates import gate_builtin
    (tmp_path / "inbox").mkdir()
    atomic_write_json(tmp_path / "inbox" / "answer-q-1.json", {"qid": "q-1", "text": "x"})
    assert not gate_builtin.pending_answers(tmp_path)
    (tmp_path / "questions" / "pending").mkdir(parents=True)
    atomic_write_json(tmp_path / "questions" / "pending" / "q-1.json", {"question": "?"})
    assert gate_builtin.pending_answers(tmp_path)


def test_a_changed_recipe_since_the_last_ok_run_is_work(tmp_path):
    import os
    import time

    from rsched.scheduling.gates import gate_prepare
    (tmp_path / "main.md").write_text("recipe")
    past = time.time() - 3600
    os.utime(tmp_path / "main.md", (past, past))
    since = __import__("datetime").datetime.fromtimestamp(past + 60).astimezone().isoformat()
    base = {"started": since, "ended": since}
    assert gate_prepare.changed_since(tmp_path, base) == ""
    (tmp_path / "main.md").write_text("recipe, revised")
    assert gate_prepare.changed_since(tmp_path, base) == "main.md"


def test_a_config_edit_is_not_a_reason_but_a_recipe_edit_still_is(tmp_path):
    """The operator's ruling (R2813, answering R2765): a routine.yaml edit must leave the gate
    applying as configured. Five of one routine's six admitted fires had bypassed its gate on
    "routine.yaml changed since the last ok run" — every one of them his own edit, three to the
    gate itself. A revised recipe (tuning.yaml, main.md, stages/) can still add work."""
    import os
    import time

    from rsched.scheduling.gates import gate_prepare
    past = time.time() - 3600
    since = __import__("datetime").datetime.fromtimestamp(past).astimezone().isoformat()
    base = {"started": since, "ended": since}
    (tmp_path / "routine.yaml").write_text("run_gate: {enabled: true}\n")
    assert gate_prepare.changed_since(tmp_path, base) == ""
    assert "routine.yaml" not in gate_prepare.CHANGE_SURFACE
    (tmp_path / "tuning.yaml").write_text("x: 1\n")
    assert gate_prepare.changed_since(tmp_path, base) == "tuning.yaml"
    os.utime(tmp_path / "tuning.yaml", (past - 60, past - 60))
    (tmp_path / "stages").mkdir()
    (tmp_path / "stages" / "scan.md").write_text("step")
    assert gate_prepare.changed_since(tmp_path, base) == "stages/scan.md"


async def test_a_fresh_routine_yaml_leaves_the_checks_to_decide(setup_gate, monkeypatch):
    """Through the real admission path: an ok run, then a config edit — the checks are asked
    and their "no work" skips the fire, instead of the edit admitting it unasked."""
    cfg, _, runner = setup_gate
    use(cfg, {"kind": "max_quiet", "days": 30})
    ok_run(cfg, earlier())
    (cfg.dir / "routine.yaml").write_text("run_gate: {enabled: true}\n")
    monkeypatch.setattr(runner_state, "engine_cmd", lambda *a, **k: pytest.fail("engine boot"))
    _, run, st = await finish(runner, cfg)
    assert st["outcome"] == "skipped"
    gate = read_json(run.run_dir / "gate.json")
    assert gate["decision"] == "skip" and gate["checks"][0]["kind"] == "max_quiet"


def test_the_last_ok_runs_own_finish_line_stamp_is_not_a_change(tmp_path):
    """A finish STAMPS the finish line (`finishline.record`: a distance per open outcome, and
    the file itself for a routine whose recipe has only a Done-when list), so that write is
    always newer than the run's start. Read against the start, every gated routine whose runs
    keep an accounting looked reconfigured at every fire — the gate could never skip one. The
    finish line counts from the last ok run's END; the operator editing it after that is still
    a change."""
    import os
    from datetime import UTC, datetime

    from rsched.config import RoutineConfig
    from rsched.scheduling.gates import gate_prepare

    cfg = RoutineConfig(slug="me", dir=tmp_path)
    started = datetime(2026, 9, 28, 8, 0, tzinfo=UTC).timestamp()
    run_dir = tmp_path / "runs" / "20260928-080000"
    run_dir.mkdir(parents=True)
    (tmp_path / "main.md").write_text("recipe")
    os.utime(tmp_path / "main.md", (started - 60, started - 60))
    stamp = tmp_path / "state" / "finish-line.json"           # the finish stamps the line…
    stamp.parent.mkdir()
    atomic_write_json(stamp, {"outcomes": [], "until": ""})
    os.utime(stamp, (started + 300, started + 300))
    atomic_write_json(run_dir / "status.json",                # …then writes its final status
                      {"run_id": "me:20260928-080000", "state": "finished", "outcome": "ok"})
    os.utime(run_dir / "status.json", (started + 301, started + 301))

    base, why = gate_prepare.baseline_says_run(cfg, "me:20260929-080000")
    assert base is not None and why == ""
    os.utime(stamp, (started + 900, started + 900))           # the operator edits it later
    _, why = gate_prepare.baseline_says_run(cfg, "me:20260929-080000")
    assert why == "state/finish-line.json changed since the last ok run"


async def test_a_routine_that_keeps_jobs_has_its_checks_answered_behind_a_builtin_reason(
        setup_gate, monkeypatch):
    """Inbox freight admits the fire before any check — but a routine that keeps JOBS needs to
    know WHICH jobs have work, so its checks are asked anyway and gate.json carries every
    answer (rsched/jobs.due_for_run reads them); the decision stays "run"."""
    from rsched.fleet import jobs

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
    from rsched.fleet import jobs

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


async def test_a_check_that_cannot_be_read_admits_the_fire_by_default(setup_gate, monkeypatch):
    """The house rule, unchanged: an unreadable check is WORK, and the row says it was
    unknown — so a reader can tell an admission by ignorance from an admission by work."""
    cfg, _, runner = setup_gate
    use(cfg, {"kind": "files_changed", "id": "intake",
              "paths": [str(cfg.dir / "no-such-folder")]})
    ok_run(cfg, earlier())
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg)
    assert marker.exists()
    gate = read_json(run.run_dir / "gate.json")
    assert gate["decision"] == "run"
    row, = gate["checks"]
    assert row["unknown"] is True and row["work"] is True
    assert "could not check" in row["reason"]
    assert "on_unknown" not in row          # the default is not recorded as a choice


async def test_a_check_declared_fail_closed_skips_when_it_cannot_be_read(setup_gate,
                                                                        monkeypatch):
    """R4207: the gate had no way to make an unreadable check fail CLOSED, so a signal that
    stayed unreadable admitted every fire — one routine's for a month. `on_unknown: skip`
    lets the routine declare that this check's unreadability means no work; the reason still
    names what could not be checked, and the row still carries `unknown`."""
    cfg, _, runner = setup_gate
    use(cfg, {"kind": "files_changed", "id": "intake", "on_unknown": "skip",
              "paths": [str(cfg.dir / "no-such-folder")]})
    ok_run(cfg, earlier())
    monkeypatch.setattr(runner_state, "engine_cmd",
                        lambda *a, **k: pytest.fail("the fire was admitted"))
    _, run, st = await finish(runner, cfg)
    assert st["outcome"] == "skipped"
    gate = read_json(run.run_dir / "gate.json")
    assert gate["decision"] == "skip"
    row, = gate["checks"]
    assert row["unknown"] is True and row["work"] is False
    assert row["on_unknown"] == "skip"
    assert "could not check" in row["reason"] and "no work" in row["reason"]


def test_a_fail_policy_the_gate_does_not_have_is_refused():
    """A typo in `on_unknown` must be refused at config time: silently ignoring it would
    leave the routine believing a check fails closed while it admits every fire."""
    from rsched.scheduling.gates import kit as gatekit

    good = [{"kind": "max_quiet", "days": 7, "on_unknown": "skip"}]
    assert gatekit.validate(good) == []
    bad = [{"kind": "max_quiet", "days": 7, "on_unknown": "fail"}]
    assert any("on_unknown" in p for p in gatekit.validate(bad))
