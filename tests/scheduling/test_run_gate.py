"""Admission uses real bounded subprocesses, isolated routine homes, and no model boot."""
import asyncio
import contextlib
import os
import signal
from pathlib import Path

import pytest

from gate_admission import fake_engine, finish, script, skip_body
from rsched.config import RoutineConfig, ServerConfig
from rsched.core.paths import read_json
from rsched.daemon import engine_process
from rsched.scheduling.gates import child, prepare


async def test_a_fire_in_the_same_second_as_a_skip_gets_its_own_run_dir(setup_gate,
                                                                         monkeypatch):
    """A gate skip ends in milliseconds; the next fire landing in the same second used the
    same `runs/<ts>` (made with exist_ok=True) and overwrote the skip's records — two run ids,
    one directory. The second fire now claims the next free second."""
    from rsched.daemon import runner as runner_mod

    cfg, _, runner = setup_gate
    script(cfg, skip_body())
    # both fires read the clock inside one second; the claim's retry reads the next one
    stamps = iter(["20260101-000000", "20260101-000000", "20260101-000001"])
    monkeypatch.setattr(runner_mod, "make_run_ts", lambda now=None: next(stamps))
    rid1, run1, _ = await finish(runner, cfg)
    rid2, run2, _ = await finish(runner, cfg)
    assert rid1 != rid2 and run1.run_dir != run2.run_dir
    assert run2.run_dir.name == "20260101-000001"
    assert read_json(run1.run_dir / "status.json")["run_id"] == rid1   # not overwritten


async def test_skip_never_builds_engine_command(setup_gate, monkeypatch):
    cfg, _, runner = setup_gate
    script(cfg, skip_body())
    monkeypatch.setattr(engine_process, "engine_cmd", lambda *a, **k: pytest.fail("engine boot"))
    rid, run, st = await finish(runner, cfg)
    assert st["run_id"] == rid and st["state"] == "finished" and st["outcome"] == "skipped"
    assert st["usage"] == {"in": 0, "out": 0} and st["turn"] == 0
    assert "no new work" in (run.run_dir / "result.md").read_text()
    assert read_json(run.run_dir / "gate.json")["decision"] == "skip"


@pytest.mark.parametrize("body", ['print("junk")', "raise SystemExit(1)",
    'print(\'{"version":true,"decision":"skip","reason":"x"}\')',
    'print("x" * 20000)', 'import sys; sys.stderr.write("x" * 20000)',
    "import time; time.sleep(30)", ""])
async def test_errors_never_skip_and_admit_the_fire(setup_gate, monkeypatch, body):
    """A gate that could not ESTABLISH an answer has not answered "do not run": every one of
    these admits the fire and records `decision: error`, never a skip. Until 0.772.0 each
    killed the fire instead, so a wrong argv, header or stdout spelling took out every
    scheduled fire of a routine until someone opened a dead run."""
    cfg, _, runner = setup_gate
    hangs = "sleep" in body
    if hangs:
        # The predicate that never answers is the DEADLINE's case. Under the fixture's 60 s
        # it slept its 30 s out and exited with empty stdout — a 30 s copy of the "" case that
        # had stopped reaching the deadline it was written for when the fixture's went from 8 s.
        cfg.run_gate.timeout_s = 2
    script(cfg, body)
    marker = fake_engine(monkeypatch, cfg)
    _, run, st = await finish(runner, cfg)
    assert marker.exists(), "an unanswerable gate must admit the fire, not kill it"
    assert st.get("outcome") != "skipped"
    gate = read_json(run.run_dir / "gate.json")
    assert gate["decision"] == "error"
    assert ("deadline exceeded" in gate["reason"]) == hangs, gate["reason"]


def test_the_console_names_the_script_the_daemon_actually_runs():
    """The gate editor tells the operator which file a custom predicate lives in. If that label
    and the daemon disagree, the operator writes a file the daemon never reads and gets a gate
    that silently never gates — the one failure mode a gate must not have, because "no gate"
    and "a gate that admits everything" look identical from outside.
    """
    root = Path(__file__).resolve().parent.parent.parent
    label = (root / "static/views/routine/settings/gate-script.js").read_text(encoding="utf-8")
    enforcer = (root / "src/rsched/scheduling/gates/prepare.py").read_text(encoding="utf-8")
    doc = (root / "docs/run-gates.md").read_text(encoding="utf-8")

    assert "scripts/admit.py" in enforcer, "the daemon's own path literal moved"
    assert "scripts/admit.py" in doc, "the doc's path literal moved"
    assert "scripts/admit.py" in label, (
        "the console must name the predicate file the daemon runs; it currently names "
        "something else, so anyone following the UI writes a file nothing reads")


@pytest.mark.parametrize("reason", ["manual", "resume", "trigger", "schedule_once"])
async def test_scope_bypasses_missing_gate(setup_gate, monkeypatch, reason):
    cfg, _, runner = setup_gate
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg, reason)
    assert marker.exists()
    assert read_json(run.run_dir / "gate.json")["decision"] == "bypass"


async def test_arriving_inbox_overrides_skip(setup_gate, monkeypatch):
    cfg, _, runner = setup_gate
    script(cfg, 'from pathlib import Path\nPath("inbox").mkdir()\n'
                'Path("inbox/msg-rep-R1.json").write_text("{}")\n' + skip_body())
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg)
    assert marker.exists() and (cfg.dir / "inbox/msg-rep-R1.json").exists()
    assert read_json(run.run_dir / "gate.json")["reason"] == "inbox arrived during gate"


async def test_existing_inbox_bypasses_missing_script(setup_gate, monkeypatch):
    cfg, _, runner = setup_gate
    (cfg.dir / "inbox").mkdir()
    (cfg.dir / "inbox/msg-rep-R1.json").write_text("{}")
    marker = fake_engine(monkeypatch, cfg)
    await finish(runner, cfg)
    assert marker.exists()


def test_the_gates_inbox_check_counts_messages_only(tmp_path):
    """The gate asks the ONE inbox predicate, fail-open: `msg-*.json` — the stem the ONE
    writer produces — and nothing else, an unparseable one counting as work. Counting ANY
    file made a queued question ANSWER read as freight the gate must admit a run for (an
    answer is exactly what does NOT start a run), and matched `paths.atomic_write`'s
    in-flight `.msg-….json.XXXX.tmp` besides."""
    d = tmp_path / "routine"
    (d / "inbox").mkdir(parents=True)
    assert not _gate_sees_freight(d)
    (d / "inbox" / "answer-q-1.json").write_text("{}")
    (d / "inbox" / ".msg-20260922T101010-ab.json.9f.tmp").write_text("{")
    assert not _gate_sees_freight(d)
    (d / "inbox" / "msg-rep-R1.json").write_text("{}")
    assert _gate_sees_freight(d)


def _gate_sees_freight(d: Path) -> bool:
    """What `prepare.child_main` decides for an inbox-mode gate on this directory."""
    import io
    import json

    cfg = RoutineConfig(slug="routine", dir=d)
    server = ServerConfig(routines_home=d.parent)
    out = io.StringIO()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("sys.stdin", io.StringIO(json.dumps({
            "routine": cfg.model_dump(mode="json"), "server": server.model_dump(mode="json"),
            "mode": "inbox"})))
        mp.setattr("sys.stdout", out)
        prepare.child_main()
    return json.loads(out.getvalue())["decision"] == "run"


@pytest.mark.parametrize("body", ['"""gate — predicate\ncalls: other\n"""',
    '"""gate — predicate\nsecrets: TOKEN\n"""',
    '# /// script\n# dependencies = ["requests"]\n# ///\n'])
async def test_unauthorized_preparation_fails_closed(setup_gate, body):
    cfg, _, runner = setup_gate
    script(cfg, body + "\n" + skip_body())
    _, _, st = await finish(runner, cfg)
    assert st["state"] == "failed"


async def test_abort_gate_reaps_and_releases(setup_gate):
    cfg, _, runner = setup_gate
    script(cfg, "import time; time.sleep(30)")
    await runner.fire(cfg)
    run = runner.active["routines", cfg.slug]
    for _ in range(100):
        if run.proc is not None:
            break
        await asyncio.sleep(.01)
    assert run.proc is not None
    await runner.abort(run.run_id, "routines")
    await asyncio.gather(*runner._supervisors)
    assert not runner.active and not run.holds_slot
    assert read_json(run.run_dir / "status.json")["state"] == "aborted"


async def test_gate_waits_for_slot(setup_gate):
    cfg, _, runner = setup_gate
    script(cfg, 'from pathlib import Path\nPath("gate-ran").touch()\n' + skip_body())
    runner.semaphore = asyncio.Semaphore(0)
    await runner.fire(cfg)
    await asyncio.sleep(.05)
    assert not (cfg.dir / "gate-ran").exists()
    runner.semaphore.release()
    await asyncio.gather(*runner._supervisors)
    assert (cfg.dir / "gate-ran").exists()


async def test_cancel_queued_supervisor_cleans_up(setup_gate):
    cfg, _, runner = setup_gate
    runner.semaphore = asyncio.Semaphore(0)
    await runner.fire(cfg)
    await asyncio.sleep(.01)
    tasks = list(runner._supervisors)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    assert not runner.active
    assert runner.semaphore._value == 0


async def test_run_decision_starts_engine(setup_gate, monkeypatch):
    cfg, _, runner = setup_gate
    script(cfg, skip_body().replace("skip", "run"))
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg)
    assert marker.exists()
    assert read_json(run.run_dir / "gate.json")["decision"] == "run"


async def test_missing_script_fails_closed(setup_gate):
    cfg, _, runner = setup_gate
    _, _, st = await finish(runner, cfg)
    assert st["state"] == "failed"


async def test_sandbox_refusal_fails_closed(setup_gate, monkeypatch):
    cfg, _, runner = setup_gate
    script(cfg, skip_body())
    # Inject only trusted bootstrap test code; run the refusal in the preparation child.
    original = child._bootstrap_cmd
    def command():
        cmd = original()
        cmd[-1] = cmd[-1].replace("child_main()", "import rsched.sandbox.sandbox as s; s.available = lambda: False; child_main()")
        return cmd
    monkeypatch.setattr(child, "_bootstrap_cmd", command)
    _, run, st = await finish(runner, cfg)
    assert st["state"] == "failed"
    assert "Landlock is unavailable" in (run.run_dir / "gate-stderr.txt").read_text()


async def test_symlink_escape_fails_closed(setup_gate, tmp_path):
    cfg, _, runner = setup_gate
    external = tmp_path / "external.py"
    external.write_text(skip_body())
    (cfg.dir / "scripts/admit.py").symlink_to(external)
    _, _, st = await finish(runner, cfg)
    assert st["state"] == "failed"


def _alive_with(token: str) -> list[int]:
    """Live processes whose argv carries `token`. A zombie's cmdline is empty, so a killed
    process reads as gone however late its parent or PID 1 reaps it."""
    found = []
    for proc in Path("/proc").iterdir():
        if proc.name.isdigit():
            with contextlib.suppress(OSError):
                if token.encode() in (proc / "cmdline").read_bytes():
                    found.append(int(proc.name))
    return found


async def test_timeout_kills_descendants(setup_gate):
    """The grandchild is looked for directly, by a token in its argv. A marker it wrote 3 s
    after it started, read 1.5 s after the run ended, could only catch an escape when the
    preparation took under half a second — and the wait cost those 1.5 s on every run.
    """
    cfg, _, runner = setup_gate
    cfg.run_gate.timeout_s = 2
    token = f"{cfg.dir}/descendant"
    script(cfg, 'import subprocess, sys, time\n'
        f'subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", {token!r}],\n'
        '                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,\n'
        '                 stderr=subprocess.DEVNULL)\n'
        'time.sleep(30)')
    _, _, st = await finish(runner, cfg)
    assert st["state"] == "failed"
    try:
        for _ in range(250):                 # the group kill is sent; let the kernel land it
            if not _alive_with(token):
                break
            await asyncio.sleep(.02)
        assert not _alive_with(token), "a descendant outlived the gate's deadline"
    finally:
        for pid in _alive_with(token):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)


async def test_a_gate_failure_reaches_the_health_stream(setup_gate, monkeypatch):
    """A gate that cannot answer admits the fire — so the run exists and the engine's own
    events will fire — but nothing JUDGED it, and that is what no surface said: the only
    durable trace was one clause inside the lane chain's `lane_chain_done` detail.
    `fire_gate_failed` is the row the nightly audit filters for, and its detail must say the
    fire ran, since `run_failed`'s clause ("no engine ever started") is now the opposite case.
    """
    import json
    cfg, server, runner = setup_gate
    script(cfg, 'print("junk")')
    marker = fake_engine(monkeypatch, cfg)
    _, run, st = await finish(runner, cfg)
    assert marker.exists() and st.get("outcome") != "skipped"
    stream = server.routines_home / ".control" / "health-events.jsonl"
    events = [json.loads(x) for x in stream.read_text(encoding="utf-8").splitlines() if x.strip()]
    failed = [e for e in events if e["event"] == "fire_gate_failed"]
    assert len(failed) == 1
    assert failed[0]["routine"] == cfg.slug and failed[0]["run_id"] == run.run_id
    assert "ADMITTED" in failed[0]["detail"]
    assert "before turn 0" not in failed[0]["detail"]
    assert not [e for e in events if e["event"] == "run_failed"]


@pytest.mark.parametrize(("uses", "decision"), [("uses: rsched-api\n", "skip"), ("", "error")])
async def test_a_predicate_reaches_the_scheduler_api_by_declaring_it(setup_gate, monkeypatch,
                                                                    uses, decision):
    """The gate's jail is composed apart from the script action's, and honours the same line."""
    cfg, _, runner = setup_gate
    fake_engine(monkeypatch, cfg)
    script(cfg, f'"""admit — is there work?\n\n{uses}net: none\n"""\n'
                "from rsched.api import DEFAULT_BUDGETS\nassert DEFAULT_BUDGETS\n" + skip_body())
    _, run, _ = await finish(runner, cfg)
    assert read_json(run.run_dir / "gate.json")["decision"] == decision
