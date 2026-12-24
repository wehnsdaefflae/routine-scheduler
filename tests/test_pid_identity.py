"""D257: a recorded pid is only this run's process while its START TIME still matches."""
# The operator approved `psutil` for "pid liveness with process create-time for the abort
# fallback (pid reuse)" and chose the ordering: the dependency was provisioned into
# `pyproject.toml` and `uv.lock` first, without an importer, because the abort path is reached by
# the daemon on a hot path and an importer landing ahead of an image refresh would have broken
# its imports. The image carries psutil now, so this is that increment.
#
# WHY A REUSED PID CANNOT SIMPLY BE WAITED FOR. A test cannot make the kernel hand a specific id
# back on demand — pids are allocated sequentially and the wrap takes the whole range. So reuse is
# constructed the other way round, which tests exactly the same predicate: the id is held by a
# LIVE process whose start time is not the one recorded. That is what a reused pid is.
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from rsched.core import pidident


def _start_from_proc(pid: int) -> float:
    """A process's start time from `/proc` alone: boot time plus field 22 of its stat line, in
    clock ticks — the kernel's own figure, read without the library under test."""
    fields = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1]
    starttime_ticks = int(fields.split()[19])
    with Path("/proc/stat").open(encoding="utf-8") as fh:
        btime = next(int(ln.split()[1]) for ln in fh if ln.startswith("btime "))
    return btime + starttime_ticks / float(os.sysconf("SC_CLK_TCK"))


def test_a_processs_start_time_is_read_as_the_kernel_keeps_it():
    """The stamp has to be the KERNEL's, not an artefact of the library — the whole reuse guard
    rests on it being unforgeable, so psutil's answer is compared with /proc's own arithmetic."""
    mine = pidident.started_at(os.getpid())
    assert mine is not None
    from_proc = _start_from_proc(os.getpid())
    assert abs(mine - from_proc) <= pidident.CREATE_TIME_TOLERANCE_S
    assert mine < time.time() + 1, "a start time is never in the future"


def test_the_same_process_is_the_same_process_across_reads():
    """Two readings of one process must agree within the tolerance, or every live run would be
    read as a stranger and nothing would ever be abortable."""
    pid = os.getpid()
    first = pidident.started_at(pid)
    assert first is not None
    time.sleep(0.05)
    assert pidident.is_same_process(pid, first) is True


def test_a_pid_whose_process_is_gone_is_not_the_recorded_one():
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    recorded = pidident.started_at(proc.pid)
    proc.wait(timeout=30)
    assert pidident.is_same_process(proc.pid, recorded) is False


def test_a_reused_pid_is_refused_rather_than_mistaken_for_the_run(tmp_path):
    """THE DECISION'S OWN TEST. A recorded pid outlives its process and the kernel reuses ids;
    what makes the two tellable apart is that the new process started LATER. Here the id is held
    by a live process and the recorded stamp is an earlier one — which is a reused pid exactly as
    the abort path meets it."""
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        live_start = pidident.started_at(proc.pid)
        assert live_start is not None
        # what a status.json written by an EARLIER process with the same id would hold
        as_recorded = live_start - 60.0
        assert pidident.is_same_process(proc.pid, as_recorded) is False
        # and the live process is still itself, so the predicate is not simply refusing
        assert pidident.is_same_process(proc.pid, live_start) is True
    finally:
        proc.kill()
        proc.wait(timeout=30)


def test_an_unrecorded_start_time_is_unknown_and_never_a_refusal():
    """Every run recorded before this shipped has no stamp, and a `None` answer is what keeps
    their behaviour exactly as it was: the caller falls back to liveness alone."""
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
    assert pidident.own_start() is not None


def test_the_engine_records_the_stamp_beside_the_pid(make_routine):
    """The writer's half, driven through a REAL context rather than a stand-in: `status.json`
    carries `pid_started` for the process that wrote it, so a reader has something to compare —
    without it the predicate is unreachable in production however well it is tested."""
    from helpers import run_context, server_for
    from rsched.core.paths import read_json
    from rsched.engine.loop import status_snapshot

    d = make_routine(slug="pid")
    ctx = run_context(d, "20261206-120000", server=server_for(d))
    status_snapshot.write(ctx)

    written = read_json(ctx.run_dir / "status.json")
    assert written["pid"] == os.getpid()
    assert pidident.recorded_start(written) is not None
    assert abs(written["pid_started"] - pidident.own_start()) <= pidident.CREATE_TIME_TOLERANCE_S


def test_the_registry_carries_the_stamp_off_disk(tmp_path):
    """The CLI's abort reads the registry rather than the file, so the stamp has to survive that
    hop — otherwise `rsched abort` keeps signalling by id alone."""
    from rsched.runs import runindex  # the run index is its own module now

    run_dir = tmp_path / "routines" / "r1" / "runs" / "20261206-120000"
    run_dir.mkdir(parents=True)
    (run_dir / "status.json").write_text(
        '{"state": "running", "pid": 4242, "pid_started": 99.5}', encoding="utf-8")
    info = runindex._read_run_fresh(run_dir, "r1")
    assert info.pid == 4242
    assert info.pid_started == 99.5


async def _sleeper():
    """A live process in a session of its own — what `abort_process` signals the GROUP of.

    asyncio's own spawn rather than `subprocess.Popen`: a blocking spawn inside an async test is
    ASYNC220, and the thing under test is async anyway.
    """
    return await asyncio.create_subprocess_exec(
        sys.executable, "-c", "import time; time.sleep(30)", start_new_session=True)


async def _reap(proc) -> None:
    if proc.returncode is None:
        proc.kill()
    await asyncio.wait_for(proc.wait(), timeout=30)


@pytest.mark.asyncio
async def test_the_abort_refuses_a_pid_the_kernel_handed_to_something_else():
    """The reader's half, and the failure this closes: `abort_process` SIGTERMs then SIGKILLs the
    pid's whole process GROUP, so a reused id means signalling a stranger. A live pid whose
    recorded start time does not match is refused before any signal is sent."""
    from rsched.daemon import runner_state

    proc = await _sleeper()
    try:
        live_start = pidident.started_at(proc.pid)
        assert live_start is not None
        assert await runner_state.abort_process(proc.pid, live_start - 60.0) is False
        assert proc.returncode is None, "the stranger's process group was never signalled"
    finally:
        await _reap(proc)


@pytest.mark.asyncio
async def test_an_abort_without_a_stamp_behaves_exactly_as_it_did():
    """A run recorded before D257 must stay abortable — the stamp narrows what is signalled, it
    does not add a precondition."""
    from rsched.daemon import runner_state

    proc = await _sleeper()
    try:
        assert await runner_state.abort_process(proc.pid, None) is True
    finally:
        await _reap(proc)


@pytest.mark.asyncio
async def test_the_matching_stamp_still_aborts():
    """And the ordinary case: the recorded process IS the live one, so it is signalled."""
    from rsched.daemon import runner_state

    proc = await _sleeper()
    try:
        assert await runner_state.abort_process(proc.pid, pidident.started_at(proc.pid)) is True
    finally:
        await _reap(proc)


def test_psutil_is_declared_rather_than_hedged_away():
    """The dependency is the decision's, not an optional extra: the abort path is the one place
    where "I cannot tell whether that pid is the process I think it is" must be answerable. A
    `try: import psutil` fallback in the production path was refused on its merits, so the
    declaration is what keeps it reachable -- and this asserts the production path actually
    holds to that, because a fallback and a declaration read identically until one is looked at.
    """
    root = Path(__file__).resolve().parents[1]
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert "psutil>=6" in pyproject
    lock = (root / "uv.lock").read_text(encoding="utf-8")
    assert 'name = "psutil"' in lock
    source = (root / "src" / "rsched" / "core" / "pidident.py").read_text(encoding="utf-8")
    assert "except ImportError" not in source
    assert "\nimport psutil\n" in source
