"""Launch-handshake ownership and declaration narrowing regressions (F457)."""
import asyncio
import contextlib
import json
import os
import signal
import sys
from pathlib import Path

import pytest

from gate_admission import fake_engine, finish, script, skip_body
from rsched.core.paths import read_json
from rsched.daemon import runner_reap, runner_state
from rsched.permissions.capabilities import CONFIG_FILE
from rsched.scheduling.gates import gate_prepare, run_gate


@pytest.mark.parametrize("cancel", ["abort", "task", "task_twice"])
async def test_delayed_engine_handle_owned_and_reaped(setup_gate, monkeypatch, cancel):
    cfg, _, runner = setup_gate
    acquired, release = asyncio.Event(), asyncio.Event()
    real_spawn = asyncio.create_subprocess_exec
    child_file = cfg.dir / "descendant.pid"
    code = (
        "import os,signal,time; from pathlib import Path; "
        "signal.signal(signal.SIGTERM, signal.SIG_IGN); pid=os.fork(); "
        f"Path({str(child_file)!r}).write_text(str(os.getpid())) if pid == 0 else None; "
        "time.sleep(60)"
    )
    monkeypatch.setattr(runner_state, "engine_cmd", lambda *a, **k: [sys.executable, "-c", code])
    events, reaps = [], []
    monkeypatch.setattr(runner.bus, "publish", events.append)
    real_reap = runner_reap.reap
    async def reap(*args):
        reaps.append(1)
        await real_reap(*args)
    monkeypatch.setattr(runner_reap, "reap", reap)
    processes = []
    async def delayed(*args, **kwargs):
        proc = await real_spawn(*args, **kwargs)
        processes.append(proc)
        async with asyncio.timeout(5):
            # External OS-process readiness cannot signal an asyncio.Event directly.
            while not child_file.exists() or not child_file.read_text():  # noqa: ASYNC110
                await asyncio.sleep(.01)
        acquired.set()
        await release.wait()
        return proc
    monkeypatch.setattr(asyncio, "create_subprocess_exec", delayed)
    await runner.fire(cfg, reason="manual")
    run = runner.active["routines", cfg.slug]   # D247: the map is keyed (home, slug)
    task = next(iter(runner._supervisors))
    try:
        await asyncio.wait_for(acquired.wait(), 5)
        assert run.proc is None
        descendant = int(child_file.read_text())
        if cancel == "abort":
            assert await runner.abort(run.run_id, "routines")
        else:
            task.cancel()
            await asyncio.sleep(0)
            if cancel == "task_twice":
                task.cancel()
                await asyncio.sleep(0)
        release.set()
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 5)
        proc = processes[0]
        assert proc.returncode is not None
        with pytest.raises(ProcessLookupError):
            os.kill(proc.pid, 0)
        # A dead orphan may briefly remain a zombie until the host's PID 1 reaps it.
        stat = Path(f"/proc/{descendant}/stat")
        async with asyncio.timeout(5):
            # Kernel process state, not an asyncio producer: bounded OS polling.
            while stat.exists() and stat.read_text().split(") ", 1)[1][0] != "Z":  # noqa: ASYNC110
                await asyncio.sleep(.01)
        assert read_json(run.run_dir / "status.json")["state"] == "aborted"
        assert not any(e["event"] == "run_started" for e in events)
        assert not runner.active and not run.holds_slot
        assert runner.semaphore._value == runner.server.max_concurrent_runs
        assert reaps == [1]
    finally:
        release.set()
        for proc in processes:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            await proc.wait()
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("declaration", [None, "none", "ro", "unauthorized", "roots"])
def test_filesystem_declarations_intersect_grants(setup_gate, monkeypatch, declaration):
    cfg, server, _ = setup_gate
    first, second, forbidden = (cfg.dir.parent / n for n in ("first", "second", "forbidden"))
    for p in (first, second, forbidden):
        p.mkdir()
    cfg.fs_write_roots = [first, second]
    text = {None: "", "none": "fs: none", "ro": f"fs: ro {first}",
            "unauthorized": f"fs: rw {forbidden}", "roots": "fs: roots"}[declaration]
    script(cfg, f'"""gate\n{text}\n"""\n' + skip_body())
    monkeypatch.setattr(gate_prepare.sandbox, "available", lambda: True)
    monkeypatch.setattr(gate_prepare.sandbox.landlock, "abi_version", lambda: 6)
    cmd, _ = gate_prepare.prepare_script(cfg, server)
    spec = json.loads(cmd[2])
    assert (str(first) in spec["ro"]) == (declaration == "ro")
    assert (str(first) in spec["rw"]) == (declaration == "roots")
    assert (str(second) in spec["rw"]) == (declaration == "roots")
    assert str(forbidden) not in spec["ro"] + spec["rw"]
    # The routine dir is always VISIBLE — a gate check runs with it as its working directory —
    # and it is no longer readable or writable WHOLESALE: D179 mounts its UNSEALED children
    # read-write, and D207 mounts the dir LIST-ONLY with what may be READ enumerated beneath it
    # (under runs/, only the dirs the depth allows). The run gate is a SECOND DOOR into the same
    # jail — it builds its own policy, before a run exists — so both are pinned here too, not
    # only in tests/test_own_dir_seal.py and tests/test_run_depth.py.
    assert str(cfg.dir) in spec["ls"] and str(cfg.dir) not in spec["ro"]
    assert str(cfg.dir / "scripts") in spec["rw"]
    assert str(cfg.dir / CONFIG_FILE) not in spec["rw"]


@pytest.mark.parametrize("declaration", ["", "garbage", "ro relative", "none, roots", "none\nfs: roots"])
def test_malformed_filesystem_fails_closed(setup_gate, declaration):
    cfg, server, _ = setup_gate
    script(cfg, f'"""gate\nfs: {declaration}\n"""\n' + skip_body())
    with pytest.raises(run_gate.GateError, match="declaration"):
        gate_prepare.prepare_script(cfg, server)


@pytest.mark.parametrize("mode", ["strict", "permissive", "off"])
async def test_actual_refusal_is_strict_in_every_server_mode(setup_gate, monkeypatch, mode):
    cfg, server, runner = setup_gate
    server.sandbox = mode
    script(cfg, skip_body())
    # Inject the unavailable capability into the actual isolated preparation process.
    original = run_gate._bootstrap_cmd
    def command():
        cmd = original()
        cmd[-1] = cmd[-1].replace("child_main()", "import rsched.sandbox.sandbox as s; s.available=lambda: False; child_main()")
        return cmd
    monkeypatch.setattr(run_gate, "_bootstrap_cmd", command)
    fake_engine(monkeypatch, cfg)
    await runner.fire(cfg)
    run = runner.active["routines", cfg.slug]
    await asyncio.gather(*runner._supervisors)
    # An unavailable sandbox is a gate that cannot ANSWER, so the fire is admitted unjudged
    # rather than killed; what this pins is the refusal's wording, which must not offer a
    # server mode as the way out.
    assert read_json(run.run_dir / "gate.json")["decision"] == "error"
    error = (run.run_dir / "gate-stderr.txt").read_text()
    assert "enable the required kernel/LSM support" in error
    assert "set `sandbox: permissive`" not in error
    assert "Changing server sandbox mode cannot relax" in error


async def test_the_gate_script_can_import_a_sibling_out_of_its_own_scripts_dir(setup_gate):
    """`-I` implies `-P`: the script's own directory stays OFF sys.path, so an admit.py that
    imports a module beside it in `scripts/` died with ModuleNotFoundError and the fire failed
    before turn 0 as "gate exited rc=1". uncensored-model-radar was dark on every fire its
    declarative checks did not admit first from 2026-11-18 on; rules-review's gate survived only
    by hand-writing its own sys.path.insert. The script ACTION runs the same files plainly for
    exactly this reason (`scriptenv`), so the two doors into `scripts/` now agree."""
    cfg, _, runner = setup_gate
    (cfg.dir / "scripts" / "sibling.py").write_text('REASON = "the sibling answered"\n')
    script(cfg, "from sibling import REASON\n"
                'print(\'{"version":1,"decision":"skip","reason":"%s"}\' % REASON)\n')
    _, run, st = await finish(runner, cfg)
    assert st["state"] != "failed", (run.run_dir / "gate-stderr.txt").read_text()
    gate = read_json(run.run_dir / "gate.json")
    assert gate["decision"] == "skip" and gate["reason"] == "the sibling answered"


def test_the_gate_interpreter_keeps_env_and_user_site_isolation(setup_gate, monkeypatch):
    """The sibling-import fix trades `-I` for `-E -s`, which is the same isolation MINUS the
    implied `-P`: PYTHONPATH and the user site directory stay ignored, so nothing outside the
    jail can inject a module into an admission predicate."""
    cfg, server, _ = setup_gate
    script(cfg, skip_body())
    monkeypatch.setattr(gate_prepare.sandbox, "available", lambda: True)
    monkeypatch.setattr(gate_prepare.sandbox.landlock, "abi_version", lambda: 6)
    cmd, _ = gate_prepare.prepare_script(cfg, server)
    assert "-I" not in cmd
    assert cmd[-3:-1] == ["-E", "-s"]
