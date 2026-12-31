"""Steering a run from its page. A click is an intent the engine reads at its next turn, except the abort,
which is a signal: it reaches the run it names and no other process, and is on record before it is
sent.
"""

from __future__ import annotations

import subprocess
import time

import pytest

from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, read_json
from rsched.daemon.active_runs import ActiveRun
from rsched.web.runs import abort
from run_builders import mk_run

TS = "20260708-100000"
RUN = f"/api/runs/steered:{TS}"


@pytest.fixture
def steered(api_client, make_routine):
    """(client, the routine dir, the dir of its one running run)."""
    routine_dir = make_routine(slug="steered")
    return api_client[0], routine_dir, mk_run(routine_dir, TS, "running")


def _end(run_dir, state: str = "finished") -> None:
    atomic_write_json(run_dir / "status.json", {"run_id": f"steered:{TS}", "state": state})


def test_pause_and_resume_are_written_for_the_engine_to_read(steered):
    client, _, run_dir = steered
    for act, paused in (("pause", True), ("resume", False)):
        assert client.post(f"{RUN}/{act}").json() == {"ok": True, "pause": paused}
        assert read_json(run_dir / "control.json")["pause"] is paused
    _end(run_dir)
    assert client.post(f"{RUN}/pause").status_code == 409


def test_a_model_switch_joins_what_is_pending_instead_of_replacing_it(steered):
    """Two quick clicks are two intents, and neither may drop a pause."""
    client, _, run_dir = steered
    client.post(f"{RUN}/pause")
    assert client.post(f"{RUN}/model", json={"model": "m"}).json()["switch"] == "main → m"
    # the uncensored role takes over on a refusal, so it has to be reachable mid-run too
    r = client.post(f"{RUN}/model", json={"model": "m", "kind": "uncensored", "effort": "high"})
    assert r.json() == {"ok": True, "switch": "uncensored → m; uncensored effort → high",
                        "armed_for_resume": False, "when": "at the next turn"}
    control = read_json(run_dir / "control.json")
    stamp = control["switch_model"].pop("ts")
    assert stamp <= now_iso()
    assert control["pause"] is True
    assert control["switch_model"] == {"main": "m", "uncensored": "m", "uncensored_effort": "high"}


def test_a_switch_the_run_could_not_apply_is_refused_and_an_ended_run_keeps_it(steered):
    client, _, run_dir = steered
    for body in ({"model": "nope"}, {"model": "m", "kind": "bogus"}, {"effort": "extreme"}, {}):
        assert client.post(f"{RUN}/model", json=body).status_code == 400
    assert not (run_dir / "control.json").exists()
    _end(run_dir)
    armed = client.post(f"{RUN}/model", json={"model": "m"}).json()
    assert armed["armed_for_resume"] is True and armed["when"] == "at this run's resume"
    assert read_json(run_dir / "control.json")["switch_model"]["main"] == "m"


def test_an_abort_never_signals_the_pid_of_an_ended_run(steered):
    """An ended run keeps the last pid it had, and the kernel hands pids out again. The stand-in
    leads a session of its own, as an engine does."""
    client, routine_dir, _ = steered
    bystander = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        ended = mk_run(routine_dir, "20260708-110000", "finished", pid=bystander.pid)
        assert client.post("/api/runs/steered:20260708-110000/abort").status_code == 409
        assert bystander.poll() is None
        assert not (ended / "abort.json").exists()
    finally:
        bystander.kill()
        bystander.wait()


def test_an_abort_stops_the_run_it_names_and_not_the_routines_live_one(steered, monkeypatch):
    client, routine_dir, _ = steered
    mk_run(routine_dir, "20260707-120000", "finished")
    aborted: list[tuple[str, str]] = []

    async def record(run_id, home, *, await_grace=True):
        aborted.append((run_id, home, await_grace))
        return True

    monkeypatch.setattr(client.app.state.runner, "abort", record)
    assert client.post("/api/runs/steered:20260707-120000/abort").status_code == 409
    assert aborted == []
    assert client.post(f"{RUN}/abort").json() == {"ok": True}
    assert aborted == [(f"steered:{TS}", "routines", False)]


@pytest.mark.parametrize("owned", [True, False], ids=["the runner's own", "a run it only finds"])
def test_an_abort_is_on_record_before_the_signal(steered, monkeypatch, owned):
    """A signal carries no sender. Written after it, the record could lose the race with the
    engine's own closing, and the run would say nobody established who stopped it."""
    client, routine_dir, _ = steered
    run_dir = mk_run(routine_dir, TS, "running", pid=4242)
    at_signal: list[tuple[int, dict]] = []

    async def signal(pid, *_started, **_kw):
        at_signal.append((pid, read_json(run_dir / "abort.json")))
        return True

    if owned:
        run = ActiveRun(slug="steered", run_id=f"steered:{TS}", run_ts=TS, run_dir=run_dir,
                        home="routines", sem=None)
        run.proc = type("Engine", (), {"pid": 4242})()
        monkeypatch.setitem(client.app.state.runner.active, ("routines", "steered"), run)
        monkeypatch.setattr("rsched.daemon.engine_process.abort_process", signal)
    else:
        monkeypatch.setattr(abort, "abort_process", signal)
    assert client.post(f"{RUN}/abort").status_code == 200
    ((pid, mark),) = at_signal
    assert pid == mark["pid"] == 4242
    assert (mark["actor"], mark["reason"]) == ("user", "aborted from the run page")
    if owned:
        assert run.user_cancel is True           # the reap closes it out as a cancel, not a crash


def test_a_run_aborted_in_the_queue_reads_aborted_at_once(steered, monkeypatch):
    """It has no engine to write its end, and its supervisor waits for a slot."""
    client, routine_dir, _ = steered
    run_dir = mk_run(routine_dir, TS, "queued")
    run = ActiveRun(slug="steered", run_id=f"steered:{TS}", run_ts=TS, run_dir=run_dir,
                    home="routines", sem=None)
    monkeypatch.setitem(client.app.state.runner.active, ("routines", "steered"), run)
    assert client.post(f"{RUN}/abort").status_code == 200
    assert run.cancelled is True
    assert client.get(RUN).json()["state"] == "aborted"


def test_run_now_hands_its_brief_to_the_runner(api_client, make_routine):
    c, _ = api_client
    make_routine(slug="briefed")
    runner = c.app.state.runner
    fired = []

    async def fire(cfg, *, reason="schedule", brief=""):
        fired.append((cfg.slug, reason, brief))
        return f"{cfg.slug}:1"

    runner.fire = fire
    assert c.post("/api/routines/briefed/run", json={"brief": "only the Q3 figures"}) \
        .status_code == 200
    assert c.post("/api/routines/briefed/run").status_code == 200
    assert fired == [("briefed", "manual", "only the Q3 figures"), ("briefed", "manual", "")]
    assert c.post("/api/routines/briefed/run", json={"brief": "x" * 301}).status_code == 422


def test_a_stop_click_is_answered_without_waiting_out_the_kill_grace(steered, monkeypatch):
    """A run is only interrupted at its next turn boundary, so the grace runs out in full on any
    run inside a long action — and the browser was made to hold its request open for all of it."""
    client, routine_dir, _ = steered
    mk_run(routine_dir, TS, "running", pid=4242)
    monkeypatch.setattr("rsched.daemon.engine_process.KILL_GRACE_S", 30)
    monkeypatch.setattr("rsched.daemon.engine_process.KILL_POLL_S", 0.01)
    monkeypatch.setattr("rsched.daemon.engine_process.pid_alive", lambda _pid: True)
    monkeypatch.setattr("rsched.daemon.engine_process.os.getpgid", lambda _pid: 99)
    monkeypatch.setattr("rsched.daemon.engine_process.os.killpg", lambda *_call: None)
    monkeypatch.setattr("rsched.core.pidident.is_same_process", lambda *_call: True)
    began = time.monotonic()
    assert client.post(f"{RUN}/abort").status_code == 200
    assert time.monotonic() - began < 1.0
