"""A gate ends when it must: its deadline covers the preparation too, an abort reaches it at any
moment, and neither leaves a process, a slot or an active run behind.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import sys
from pathlib import Path

import pytest

from daemon_builders import until
from gate_admission import fake_engine, finish, script
from rsched.core.paths import atomic_write_json, read_json
from rsched.daemon import active_runs, engine_process, runner_reap
from rsched.scheduling.gates import admission, child


def _patch_preparation(monkeypatch, code):
    """Run `code` in the gate process before it reads its request."""
    original = child._bootstrap_cmd

    def command():
        cmd = original()
        cmd[-1] = cmd[-1].replace("child_main()", code + "; child_main()")
        return cmd
    monkeypatch.setattr(child, "_bootstrap_cmd", command)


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


@pytest.fixture
def token(tmp_path):
    """Marks a descendant's argv; whatever still carries it when the test ends is killed."""
    mark = f"{tmp_path}/descendant"
    yield mark
    for pid in _alive_with(mark):
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


@pytest.fixture
def out_of_time(setup_gate, monkeypatch):
    """Runs the gate's deadline out on call, so a test decides what has happened by then: a real
    one, short enough to wait for, is over on a busy machine before the gate process has begun."""
    setup_gate[0].run_gate.timeout_s = 300
    real, deadlines = asyncio.timeout, []

    def timeout(delay):
        deadline = real(delay)
        if delay == 300:
            deadlines.append(deadline)
        return deadline
    monkeypatch.setattr(asyncio, "timeout", timeout)

    def expire():
        assert deadlines, "the gate is under no deadline"
        for deadline in deadlines:
            deadline.reschedule(asyncio.get_running_loop().time())
    return expire


# ---- the deadline ---------------------------------------------------------------------------


async def test_the_deadline_covers_the_preparation_and_the_loop_stays_live(
        setup_gate, monkeypatch, out_of_time):
    """A tick runs while the gate hangs: awaited on the loop, a gate would hold every fire."""
    cfg, _, runner = setup_gate
    _patch_preparation(monkeypatch, "import time; time.sleep(30)")
    fake_engine(monkeypatch, cfg)
    fire = asyncio.create_task(finish(runner, cfg))
    await until(lambda: runner.is_active("routines", cfg.slug)
                and runner.active["routines", cfg.slug].proc)
    out_of_time()
    async with asyncio.timeout(20):                      # the preparation sleeps for 30
        _, run, _ = await fire
    assert "deadline exceeded" in read_json(run.run_dir / "gate.json")["reason"]


async def test_the_deadline_kills_what_the_gate_started(setup_gate, monkeypatch, token,
                                                        out_of_time):
    cfg, _, runner = setup_gate
    script(cfg, "import subprocess, sys, time\n"
        f'subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", {token!r}],\n'
        "                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,\n"
        "                 stderr=subprocess.DEVNULL)\n"
        "time.sleep(30)")
    fake_engine(monkeypatch, cfg)
    fire = asyncio.create_task(finish(runner, cfg))
    await until(lambda: _alive_with(f"{token}\0"))
    out_of_time()
    await fire
    await until(lambda: not _alive_with(f"{token}\0"), 10)     # sooner than it would end itself


async def test_a_descendant_holding_the_pipes_does_not_hold_the_gate(setup_gate, monkeypatch, token,
                                                                     out_of_time):
    """One that left the gate's group survives the kill with the pipes it inherited, and waiting
    for those to close would keep the gate, and its slot, for as long as it lives."""
    cfg, _, runner = setup_gate
    _patch_preparation(
        monkeypatch,
        "import subprocess, sys, time; "
        f"subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)', {token!r}], "
        "start_new_session=True); time.sleep(30)")
    fake_engine(monkeypatch, cfg)
    fire = asyncio.create_task(finish(runner, cfg))
    # the gate's own argv spells the token too, inside its code: the descendant's ends with it
    await until(lambda: _alive_with(f"{token}\0"))
    out_of_time()
    async with asyncio.timeout(20):                      # the descendant sleeps for 30
        _, run, _ = await fire
    assert "deadline exceeded" in read_json(run.run_dir / "gate.json")["reason"]
    assert _alive_with(f"{token}\0")


# ---- the abort ------------------------------------------------------------------------------


@pytest.mark.parametrize("moment", ["preparing", "judging"])
async def test_an_abort_ends_the_gate_and_leaves_nothing_behind(setup_gate, monkeypatch, moment):
    cfg, _, runner = setup_gate
    judging = cfg.dir / "judging"
    script(cfg, f"import time\nfrom pathlib import Path\nPath({str(judging)!r}).touch()\n"
                "time.sleep(30)")
    if moment == "preparing":
        _patch_preparation(monkeypatch, "import time; time.sleep(30)")
    await runner.fire(cfg)
    run = runner.active["routines", cfg.slug]
    await until(lambda: run.proc is not None if moment == "preparing" else judging.exists())
    pid = run.proc.pid
    await runner.abort(run.run_id, "routines")
    await asyncio.gather(*runner._supervisors)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    assert not runner.active and not run.holds_slot
    assert read_json(run.run_dir / "status.json")["state"] == "aborted"


async def test_a_supervisor_cancelled_while_queued_takes_no_slot(setup_gate):
    cfg, _, runner = setup_gate
    runner.semaphore = asyncio.Semaphore(0)
    await runner.fire(cfg)
    [task] = runner._supervisors
    await asyncio.sleep(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert not runner.active
    assert runner.semaphore._value == 0


async def test_cancel_after_admission_never_spawns(setup_gate, monkeypatch):
    cfg, _, runner = setup_gate
    async def admitted(run, *args):
        await asyncio.sleep(0)
        run.cancelled = True
        return True
    monkeypatch.setattr(admission, "admit", admitted)
    monkeypatch.setattr(engine_process, "engine_cmd", lambda *a, **k: pytest.fail("engine boot"))
    await finish(runner, cfg)


def test_terminal_preserves_prior_telemetry(tmp_path):
    run = active_runs.ActiveRun(slug="r", run_id="r:t", run_ts="t", run_dir=tmp_path)
    atomic_write_json(tmp_path / "status.json", {"turn": 19, "usage": {"in": 321, "out": 45}})
    admission.terminal(run, "aborted", "failed", "cancelled")
    st = read_json(tmp_path / "status.json")
    assert st["turn"] == 19 and st["usage"] == {"in": 321, "out": 45}


@pytest.mark.parametrize("cancel", ["abort", "task", "task_twice"])
async def test_an_engine_cancelled_while_it_starts_is_still_reaped(setup_gate, monkeypatch, cancel):
    """Cancelled between the spawn and the moment its handle is known, the engine is still found,
    killed with its descendants, and reaped once."""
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
    monkeypatch.setattr(engine_process, "engine_cmd", lambda *a, **k: [sys.executable, "-c", code])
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
        await until(lambda: child_file.exists() and child_file.read_text())
        acquired.set()
        await release.wait()
        return proc
    monkeypatch.setattr(asyncio, "create_subprocess_exec", delayed)
    await runner.fire(cfg, reason="manual")
    run = runner.active["routines", cfg.slug]
    task = next(iter(runner._supervisors))
    try:
        await asyncio.wait_for(acquired.wait(), 20)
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
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 20)
        proc = processes[0]
        assert proc.returncode is not None
        with pytest.raises(ProcessLookupError):
            os.kill(proc.pid, 0)
        # A dead orphan may briefly remain a zombie until the host's PID 1 reaps it.
        stat = Path(f"/proc/{descendant}/stat")
        await until(lambda: not stat.exists() or stat.read_text().split(") ", 1)[1][0] == "Z")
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
