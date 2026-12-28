"""Writing a dead run's ending: what it records about how the run died, that its fsyncing writes
and the run retention stay off the event loop, and that the run leaves `runner.active` on every
path, but only once its ending is on disk for whoever waited for it to go.
"""

from __future__ import annotations

import asyncio
import threading

import pytest

from daemon_builders import settled
from helpers import health_events, tmp_server
from rsched.config import RoutineConfig, load_routine
from rsched.core.paths import read_json
from rsched.daemon import runner_reap
from rsched.daemon.events import EventBus
from rsched.daemon.reap import closeout
from rsched.daemon.runner import Runner
from rsched.runs.registry import read_run
from run_builders import mk_run
from servers import make_test_server


class _Order(dict):
    """`runner.active` as a dict that records when its key was released. A plain dict's `pop`
    cannot be monkeypatched (it is a C method), and the ORDER against the close-out is exactly
    what these guards exist to pin.
    """

    def __init__(self, log: list[str]):
        super().__init__()
        self._log = log

    def pop(self, *a, **kw):
        self._log.append("pop")
        return super().pop(*a, **kw)


class _Run:
    """The minimal ActiveRun the reap touches on its cancelled-before-spawn path."""

    proc = None
    cancelled = user_cancel = False
    stalled = ""
    holds_slot = False

    def __init__(self, slug: str, run_dir, ts: str):
        self.slug, self.home = slug, "routines"
        self.run_id, self.run_ts = f"{slug}:{ts}", ts
        self.run_dir = run_dir


@pytest.fixture
def writes(monkeypatch):
    """Which thread each close-out write ran on, and its order against the pop."""
    record: dict = {"threads": [], "order": []}
    real = closeout.close_out

    def watched(*a, **kw):
        record["threads"].append(threading.current_thread().name)
        record["order"].append("close_out")
        return real(*a, **kw)

    monkeypatch.setattr(closeout, "close_out", watched)
    return record


async def test_the_close_out_writes_run_off_the_loop_thread(tmp_path, make_routine, writes):
    d = make_routine(slug="reaped")
    server = make_test_server(tmp_path)
    run_dir = mk_run(d, "20260708-110000", "running", turn=2)

    loop_thread = threading.current_thread().name
    await closeout.aclose_out(server.routines_home, run_dir, "reaped:20260708-110000",
                              "engine exited rc=-9 without a finish", status="aborted")

    assert writes["threads"], "the close-out never ran"
    assert loop_thread not in writes["threads"], (
        f"the close-out wrote on the loop thread {loop_thread!r}")
    assert read_json(run_dir / "status.json")["state"] == "aborted"
    assert (run_dir / "result.md").read_text().startswith("engine exited rc=-9")


def test_the_close_out_needs_no_running_loop(tmp_path, make_routine):
    """The boot reap calls it with no loop to hand work to, so it is synchronous. A crashed
    engine reads `failed`, and the cause is a field: "what killed these runs?" must be answerable
    by a filter, not by reading prose."""
    run_dir = mk_run(make_routine(slug="crasher"), "20260708-130000", "running", turn=1)
    with pytest.raises(RuntimeError):
        asyncio.get_running_loop()
    server = tmp_server(tmp_path, create=False)
    closeout.close_out(server.routines_home, run_dir, "crasher:20260708-130000",
                       "engine exited rc=-9 without a finish", rc=-9)
    info = read_run(run_dir, "crasher")
    assert info.state == "failed" and "rc=-9" in info.summary
    assert read_json(run_dir / "status.json")["question"] is None
    assert (run_dir / "result.md").read_text().startswith("engine exited rc=-9")
    [event] = health_events(server.routines_home)
    assert event["cause"] == "oom_kill"


async def test_active_is_released_after_the_status_is_written(tmp_path, make_routine, writes):
    """Whoever waits for a run to leave `active` then reads its status.json and result.md."""
    d = make_routine(slug="ordered")
    runner = Runner(make_test_server(tmp_path), EventBus())
    run_dir = mk_run(d, "20260708-140000", "running", turn=3)
    run = _Run("ordered", run_dir, "20260708-140000")
    runner.active = _Order(writes["order"])
    runner.active[("routines", "ordered")] = run
    cfg, _ = load_routine(d)

    await runner_reap.reap(runner, run, cfg, b"")

    assert writes["order"] == ["close_out", "pop"], (
        f"the active key was released before the close-out wrote: {writes['order']}")
    assert ("routines", "ordered") not in runner.active


async def test_active_is_released_even_when_the_close_out_raises(tmp_path, make_routine,
                                                                 monkeypatch):
    """A leaked key blocks every later run of the routine and the restart that would clear it."""
    d = make_routine(slug="failing")
    runner = Runner(make_test_server(tmp_path), EventBus())
    run_dir = mk_run(d, "20260708-150000", "running", turn=3)

    def boom(*a, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(closeout, "close_out", boom)
    run = _Run("failing", run_dir, "20260708-150000")
    runner.active[("routines", "failing")] = run
    cfg, _ = load_routine(d)

    with pytest.raises(OSError, match="disk full"):
        await runner_reap.reap(runner, run, cfg, b"")
    assert ("routines", "failing") not in runner.active, "the active key leaked"


async def test_retention_runs_off_the_event_loop(tmp_path, monkeypatch):
    """It deletes whole run directories and compresses transcripts: on the loop's own thread that
    would hold every request, stream and tick."""
    runner = Runner(tmp_server(tmp_path), EventBus())
    seen = []
    monkeypatch.setattr("rsched.runs.retention.apply_retention",
                        lambda *a: seen.append(threading.current_thread()))
    cfg = RoutineConfig(slug="retained", dir=runner.server.routines_home / "retained")
    runner_reap.prune_runs(runner, cfg)
    assert seen == []                                   # the reap did not wait for it
    await settled(runner)
    assert len(seen) == 1 and seen[0] is not threading.current_thread()
