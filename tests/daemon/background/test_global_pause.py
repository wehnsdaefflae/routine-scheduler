"""The global pause holds what would start work and lets finished work through: a routine marked at
the pause click stops before its next turn, a detached task is neither started nor its owner woken,
and a finished task is still handed back.
"""

from types import SimpleNamespace

import pytest

from detached_fakes import (
    DetachedFakeRunner,
    detached_owner,
    detached_request,
    detached_server,
    detached_task,
)
from rsched.config import ServerConfig
from rsched.core.paths import atomic_write_json, read_json
from rsched.daemon.background.detached import DetachedManager
from rsched.engine.loop import control
from rsched.engine.loop.control import pause_gate
from rsched.scheduling import pause

# ---- a live run, held at its next turn --------------------------------------------------------


@pytest.fixture
def gate(tmp_path, monkeypatch):
    """A run at its turn boundary: the statuses it wrote, and `waits`, what each wait does."""
    server = ServerConfig(routines_home=tmp_path / "routines")
    root = server.routines_home / "worker" / "runs" / "20260913-000000"
    root.mkdir(parents=True)
    statuses, suspended, waits = [], [], []
    ctx = SimpleNamespace(root_run_dir=root, server=server, place=None,
                          write_status=statuses.append, credit_suspended=suspended.append)
    monkeypatch.setattr(control.time, "sleep", lambda _s: waits.pop(0)())
    return SimpleNamespace(
        server=server, control=root / "control.json", statuses=statuses, suspended=suspended,
        waits=waits, loop=SimpleNamespace(ctx=ctx, _aborted=lambda: False))


def test_lifting_the_global_pause_does_not_release_a_run_paused_on_its_own(gate):
    atomic_write_json(gate.control, {"scheduling_pause": True, "pause": True})
    pause.set_paused(gate.server, True)
    gate.waits += [lambda: pause.set_paused(gate.server, False),
                   lambda: atomic_write_json(gate.control,
                                             {"scheduling_pause": True, "pause": False})]
    pause_gate(gate.loop, poll_s=0)
    assert gate.waits == []                              # it waited through both
    assert gate.statuses == ["paused", "running"]
    assert len(gate.suspended) == 1


def test_a_marked_run_is_held_for_the_pause_it_was_marked_in_only(gate):
    pause.set_paused(gate.server, True)
    cycle = pause.generation(gate.server)
    atomic_write_json(gate.control, {"scheduling_pause": cycle})
    gate.waits.append(lambda: pause.set_paused(gate.server, False))
    pause_gate(gate.loop, poll_s=0)
    assert gate.statuses == ["paused", "running"]
    assert len(gate.suspended) == 1
    assert read_json(gate.control) == {"scheduling_pause": cycle}
    # a later pause is another cycle: the old mark holds nothing
    pause.set_paused(gate.server, True)
    assert pause.generation(gate.server) != cycle
    gate.statuses.clear()
    pause_gate(gate.loop, poll_s=0)
    assert gate.statuses == []


# ---- a detached task ------------------------------------------------------------------------


async def test_pause_holds_detached_intake(tmp_path):
    """Held, not dropped: the request stays spooled until the pause lifts."""
    server = detached_server(tmp_path)
    owner = detached_owner(server)
    fr = DetachedFakeRunner()
    mgr = DetachedManager(server, fr)
    detached_request(server, "bg-1", owner)
    pause.set_paused(server, True)
    await mgr.tick()
    assert fr.fired == []
    assert (server.background_home / ".requests" / "bg-1.json").exists()
    assert not (server.background_home / "bg-1").exists()
    pause.set_paused(server, False)
    await mgr.tick()
    assert ("bg-1", "detached") in fr.fired
    assert not (server.background_home / ".requests" / "bg-1.json").exists()


async def test_boot_reconcile_under_a_pause_starts_nothing(tmp_path):
    """The boot pass runs before the tick loop ever asks about the pause, so the hold is the
    manager's own."""
    server = detached_server(tmp_path)
    owner = detached_owner(server)
    detached_task(server, "bg-1", owner, summary="done post-restart")
    detached_request(server, "bg-2", owner)
    fr = DetachedFakeRunner()
    pause.set_paused(server, True)
    await DetachedManager(server, fr).reconcile()
    assert fr.fired == [] and fr.resumed == []
    assert list((owner / "inbox").glob("msg-bg-*.json"))   # the finished task is still handed back


async def test_pause_delivers_the_finished_task_but_holds_the_wake(tmp_path):
    """A delivery starts nothing and is durable; a wake starts a run leg. The wake is taken from
    what is on disk, so the first tick after the pause does it."""
    server = detached_server(tmp_path)
    owner = detached_owner(server)
    task = detached_task(server, "bg-1", owner, summary="found 42 rows", artifact=True)
    fr = DetachedFakeRunner()
    mgr = DetachedManager(server, fr)
    pause.set_paused(server, True)
    await mgr.tick()
    msgs = list((owner / "inbox").glob("msg-bg-*.json"))
    assert len(msgs) == 1 and read_json(msgs[0])["via"] == "background"
    assert (owner / "artifacts" / "from-bg-bg-1" / "report.md").exists()
    assert (task / "delivered.json").exists()
    assert read_json(owner / "state" / "background.json")[0]["delivered"] is True
    assert fr.resumed == []                                # a resume is a run leg: held
    pause.set_paused(server, False)
    await mgr.tick()
    assert fr.resumed and fr.resumed[0][0] == "c-1" and fr.resumed[0][2] == "detached"
