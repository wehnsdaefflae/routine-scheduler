"""The daemon's event loop must never perform the close-out's four fsyncing writes (the operator's ruling: the loop should never fsync, regardless of what those writes currently measure on local disk) — and moving them off it must not disturb the two orderings the rest of the system reads: `runner.active` is released on EVERY path, which is the leak no restart can clear because the leak blocks the restart, and it is released only AFTER the status rewrite, because every surface that waits for a run to disappear from `active` then reads its status.json and result.md."""

from __future__ import annotations

import asyncio
import threading

import pytest

from rsched.config import load_routine
from rsched.core.paths import read_json
from rsched.daemon import runner_reap
from rsched.daemon.events import EventBus
from rsched.daemon.reap import closeout
from rsched.daemon.runner import Runner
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
    holds_slot = False

    def __init__(self, slug: str, run_dir, ts: str):
        self.slug, self.home = slug, "routines"
        self.run_id, self.run_ts = f"{slug}:{ts}", ts
        self.run_dir = run_dir


@pytest.fixture
def writes(monkeypatch):
    """Which thread each close-out write ran on, and its order against the pop."""
    record: dict = {"threads": [], "order": []}
    real = closeout._write

    def watched(*a, **kw):
        record["threads"].append(threading.current_thread().name)
        record["order"].append("close_out")
        return real(*a, **kw)

    monkeypatch.setattr(closeout, "_write", watched)
    return record


async def test_the_close_out_writes_run_off_the_loop_thread(tmp_path, make_routine, writes):
    """The ruling itself: the writes happen on a worker thread, never the loop's own."""
    d = make_routine(slug="reaped")
    runner = Runner(make_test_server(tmp_path), EventBus())
    run_dir = mk_run(d, "20260708-110000", "running", turn=2)

    loop_thread = threading.current_thread().name
    await runner_reap.aclose_out(runner, run_dir, "reaped:20260708-110000",
                                 "engine exited rc=-9 without a finish", status="aborted")

    assert writes["threads"], "the close-out never ran"
    assert loop_thread not in writes["threads"], (
        f"the close-out wrote on the loop thread {loop_thread!r}")
    assert read_json(run_dir / "status.json")["state"] == "aborted"
    assert (run_dir / "result.md").read_text().startswith("engine exited rc=-9")


async def test_the_boot_path_still_closes_out_synchronously(tmp_path, make_routine):
    """`recover_orphans` calls `close_out` directly, so the synchronous entry point must keep
    working and reach the same bytes.
    """
    d = make_routine(slug="orphaned")
    runner = Runner(make_test_server(tmp_path), EventBus())
    run_dir = mk_run(d, "20260708-120000", "running", turn=5)

    runner_reap.close_out(runner, run_dir, "orphaned:20260708-120000",
                          "orphaned: process gone at daemon boot",
                          status="aborted", cause="daemon_restart")

    st = read_json(run_dir / "status.json")
    assert (st["state"], st["question"]) == ("aborted", None)
    assert (run_dir / "result.md").read_text().startswith("orphaned:")


def test_close_out_needs_no_running_loop(tmp_path, make_routine):
    """Its own guard, because it is the constraint that shaped the split: the boot reap has no
    event loop at all, so `close_out` may never require one.
    """
    d = make_routine(slug="booted")
    runner = Runner(make_test_server(tmp_path), EventBus())
    run_dir = mk_run(d, "20260708-130000", "running", turn=1)

    with pytest.raises(RuntimeError):
        asyncio.get_running_loop()          # proving there is none here
    runner_reap.close_out(runner, run_dir, "booted:20260708-130000", "no loop needed",
                          status="aborted")
    assert read_json(run_dir / "status.json")["state"] == "aborted"


async def test_active_is_released_after_the_status_is_written(tmp_path, make_routine, writes):
    """The ordering every waiter depends on. `active` is what `resume()` refuses on and what
    the restart drain reads, and the suite waits for a run to leave it before reading
    status.json — so the key is released only once the close-out has written.
    """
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
    """The leak the supervisor's own comment describes: `reap` is the ONLY caller that releases
    the key, and no restart can clear a leak that blocks the restart. So a failing close-out
    must still release it.
    """
    d = make_routine(slug="failing")
    runner = Runner(make_test_server(tmp_path), EventBus())
    run_dir = mk_run(d, "20260708-150000", "running", turn=3)

    def boom(*a, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(closeout, "_write", boom)
    run = _Run("failing", run_dir, "20260708-150000")
    runner.active[("routines", "failing")] = run
    cfg, _ = load_routine(d)

    with pytest.raises(OSError, match="disk full"):
        await runner_reap.reap(runner, run, cfg, b"")
    assert ("routines", "failing") not in runner.active, "the active key leaked"
