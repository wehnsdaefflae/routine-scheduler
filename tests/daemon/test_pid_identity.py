"""A recorded pid is a run's process only while it names a live PROCESS, outside the daemon's own
group, whose START TIME matches the one recorded: the abort signals a whole process group, so a
reused id would mean killing a stranger.
"""
# A test cannot make the kernel hand one id out twice, so reuse is built the other way round: a
# live process whose recorded start time is an earlier one, which is what a reused pid is.
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from helpers import run_context, server_for
from rsched.core import pidident
from rsched.core.paths import read_json
from rsched.daemon import engine_process
from rsched.engine.loop import status_snapshot
from rsched.runs import registry


@pytest.fixture
async def stranger(monkeypatch):
    """A live process that leads a session of its own, as an engine does."""
    monkeypatch.setattr(engine_process, "KILL_POLL_S", 0.01)
    proc = await asyncio.create_subprocess_exec("sleep", "60", start_new_session=True)
    yield proc
    if proc.returncode is None:
        proc.kill()
    await proc.wait()


def _start_from_proc(pid: int) -> float:
    """A process's start time from `/proc` alone: boot time plus field 22 of its stat line, in
    clock ticks — the kernel's own figure, read without the library under test."""
    fields = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1]
    with Path("/proc/stat").open(encoding="utf-8") as fh:
        btime = next(int(ln.split()[1]) for ln in fh if ln.startswith("btime "))
    return btime + int(fields.split()[19]) / float(os.sysconf("SC_CLK_TCK"))


def test_a_start_time_is_read_as_the_kernel_keeps_it():
    mine = pidident.started_at(os.getpid())
    assert mine is not None
    assert abs(mine - _start_from_proc(os.getpid())) <= pidident.CREATE_TIME_TOLERANCE_S
    assert mine < time.time() + 1
    assert pidident.is_same_process(os.getpid(), mine) is True


def test_a_pid_whose_process_is_gone_is_not_the_recorded_one():
    proc = subprocess.Popen(["true"])
    recorded = pidident.started_at(proc.pid)
    proc.wait(timeout=30)
    assert pidident.is_same_process(proc.pid, recorded) is False


def test_without_a_stamp_the_answer_is_unknown_never_a_refusal():
    """A run whose record carries no stamp is judged by liveness alone, so it stays abortable."""
    assert pidident.is_same_process(os.getpid(), None) is None
    assert pidident.recorded_start({}) is None
    assert pidident.recorded_start(None) is None
    assert pidident.recorded_start({"pid_started": "not a number"}) is None
    assert pidident.recorded_start({"pid_started": 123.5}) == 123.5
    assert pidident.recorded_start({"pid_started": 7}) == 7.0


def test_no_pid_at_all_is_answered_without_raising():
    assert pidident.started_at(None) is None
    assert pidident.started_at(0) is None
    assert pidident.is_same_process(None, 1.0) is False


def test_the_stamp_travels_from_the_engine_to_the_registry(make_routine):
    """Written beside the pid by the engine, read back through the registry, which is where the
    command-line abort gets it: lost on either hop, the abort signals by id alone."""
    d = make_routine(slug="pid")
    ctx = run_context(d, "20261206-120000", server=server_for(d))
    status_snapshot.write(ctx)
    written = read_json(ctx.run_dir / "status.json")
    assert written["pid"] == os.getpid()
    assert abs(written["pid_started"] - pidident.own_start()) <= pidident.CREATE_TIME_TOLERANCE_S
    info = registry.read_run(ctx.run_dir, "pid")
    assert (info.pid, info.pid_started) == (written["pid"], written["pid_started"])


async def test_an_abort_refuses_a_pid_handed_to_another_process(stranger):
    earlier = pidident.started_at(stranger.pid) - 60.0
    assert await engine_process.abort_process(stranger.pid, earlier) is False
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(asyncio.shield(stranger.wait()), 0.05)


@pytest.mark.parametrize("stamped", [True, False])
async def test_an_abort_ends_the_recorded_process(stranger, stamped):
    started = pidident.started_at(stranger.pid) if stamped else None
    assert await engine_process.abort_process(stranger.pid, started) is True
    assert await stranger.wait() < 0


async def test_an_abort_never_signals_the_daemons_own_group(monkeypatch):
    """A stale record may name the daemon or one of its threads; signalling that group would stop
    the daemon itself."""
    sent = []
    monkeypatch.setattr(engine_process.os, "killpg", lambda *call: sent.append(call))
    assert await engine_process.abort_process(os.getpid()) is False
    assert sent == []


def test_a_thread_id_is_not_a_live_process():
    """kill(pid, 0) answers for a thread id too: a stale pid since held by one of the daemon's
    threads would read as a live engine, and its orphan would never be reaped."""
    tid, started, hold = [], threading.Event(), threading.Event()

    def work():
        tid.append(threading.get_native_id())
        started.set()
        hold.wait(30)

    worker = threading.Thread(target=work)
    worker.start()
    try:
        assert started.wait(30)
        assert engine_process.pid_alive(os.getpid())
        assert not engine_process.pid_alive(tid[0])
    finally:
        hold.set()
        worker.join()


def test_a_missing_psutil_is_an_import_error_not_a_weaker_answer():
    """The start-time check is what tells a reused pid apart, so there is no fallback without the
    library: a daemon that cannot answer must not start."""
    code = "import sys; sys.modules['psutil'] = None; import rsched.core.pidident"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          timeout=60, check=False)
    assert done.returncode == 1 and "psutil" in done.stderr


async def test_the_grace_still_kills_when_the_caller_was_let_go(stranger):
    """A stop click is answered at once, so the grace and the SIGKILL that ends it run with
    nobody waiting on them — the process still dies."""
    assert await engine_process.abort_process(stranger.pid, None, await_grace=False) is True
    assert await stranger.wait() < 0
