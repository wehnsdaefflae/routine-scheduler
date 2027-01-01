"""The net under the run guard: once a run's engine is gone, the daemon ends every process that
still carries that run's mark, before it frees the run's slot (`runner_reap.end_leftovers`).
"""

from __future__ import annotations

import logging
import os
import subprocess
from types import SimpleNamespace

from daemon_builders import settled, stub_engine
from helpers import pid_alive, tmp_server
from rsched.config import load_routine
from rsched.core import leftovers
from rsched.daemon import runner_reap
from rsched.daemon.events import EventBus
from rsched.daemon.runner import Runner

TS = "20260708-160000"

#: An engine that dies without an ending and leaves a process behind the way a killed guard
#: leaves a util's server: in a session of its own, carrying the run's mark, and holding none of
#: the engine's pipes — a jailed command's output goes to files. It exits only once the process
#: it left is the sleeper itself: a real run's commands carry the mark from their first moment,
#: this stand-in's only from its exec.
LEAVES_ONE = ('RSCHED_RUN="$PWD@{TS}" setsid sleep 300 >/dev/null 2>&1 & '
              'until [ "$(cat /proc/$!/comm)" = sleep ]; do sleep 0.01; done; '
              "echo $! > sleeper.pid")


def _left_behind(mark: str) -> subprocess.Popen[bytes]:
    return subprocess.Popen(["sleep", "300"], env={**os.environ, leftovers.RUN_MARK: mark},
                            start_new_session=True)


async def test_the_net_ends_what_carries_this_runs_mark_and_says_so(tmp_path, caplog):
    """The mark names one run of one routine: the same routine's other run keeps its process."""
    cfg = SimpleNamespace(dir=tmp_path / "routines" / "netted")
    run = SimpleNamespace(slug="netted", run_id=f"netted:{TS}", run_ts=TS)
    ours = _left_behind(leftovers.run_mark(str(cfg.dir), TS))
    theirs = _left_behind(leftovers.run_mark(str(cfg.dir), "20260708-170000"))
    try:
        with caplog.at_level(logging.WARNING, logger="rsched.daemon.runner_reap"):
            await runner_reap.end_leftovers(run, cfg)
        assert not pid_alive(ours.pid)
        assert pid_alive(theirs.pid)
        assert f"leftover_processes routine=netted run=netted:{TS} ended=1" in caplog.text
        assert "sleep 300" in caplog.text
    finally:
        for proc in (ours, theirs):
            proc.kill()
            proc.wait()


async def test_a_run_that_left_nothing_logs_nothing(tmp_path, caplog):
    run = SimpleNamespace(slug="clean", run_id=f"clean:{TS}", run_ts=TS)
    with caplog.at_level(logging.WARNING, logger="rsched.daemon.runner_reap"):
        await runner_reap.end_leftovers(run, SimpleNamespace(dir=tmp_path / "clean"))
    assert caplog.text == ""


async def test_the_runner_ends_a_dead_engines_leftover_before_it_frees_the_slot(
        make_routine, tmp_path, monkeypatch):
    """Through the real runner and a real process: the engine is gone, its leftover is not, and
    the slot is still held while the net runs — the leftover uses what the slot stands for.
    """
    cfg, _ = load_routine(make_routine(slug="leaky"))
    stub_engine(monkeypatch, LEAVES_ONE)
    held: list[bool] = []
    real = runner_reap.end_leftovers

    async def watched(run, cfg):
        held.append(run.holds_slot)
        await real(run, cfg)

    monkeypatch.setattr(runner_reap, "end_leftovers", watched)
    runner = Runner(tmp_server(tmp_path, create=False, max_concurrent_runs=1), EventBus())
    await runner.fire(cfg)
    await settled(runner)
    assert held == [True]
    assert not pid_alive(int((cfg.dir / "sleeper.pid").read_text(encoding="utf-8")))
