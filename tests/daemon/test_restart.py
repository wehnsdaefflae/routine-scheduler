"""The daemon's own restart waits: a request keeps everything scheduling, a live run is never
killed for it, and the exit comes only after a quiet gap with nothing active.
"""

import json
from types import SimpleNamespace

import pytest

import rsched.daemon.scheduler as sched_mod
from daemon_builders import quiet_scheduler, tick_due
from helpers import tmp_server
from rsched.daemon import restart
from run_builders import FakeRunner


@pytest.mark.parametrize(("requested", "active", "idle_long_enough", "action"), [
    (False, [], False, "idle"),
    (False, ["running"], True, "idle"),
    (True, ["running"], False, "wait"),
    (True, ["running"], True, "wait"),            # active: the idle clock does not matter
    (True, [], False, "wait"),
    (True, [], True, "restart"),
    (True, ["waiting_user"], False, "defer"),     # never out from under a live conversation
    (True, ["waiting_user"], True, "defer"),
    (True, ["running", "paused"], True, "defer"),
    (True, ["queued"], True, "wait"),             # waits for a slot, not for a person
])
def test_what_a_requested_restart_does(requested, active, idle_long_enough, action):
    assert restart.restart_action(requested, active, idle_long_enough) == action


def test_a_request_is_a_file_naming_who_asked(tmp_path):
    server = tmp_server(tmp_path)
    assert restart.restart_requested(server) is False
    restart.clear_request(server)                       # nothing to clear is no error
    restart.request(server, via="web-settings")
    assert restart.restart_requested(server) is True
    path = restart.sentinel_path(server)
    assert json.loads(path.read_text())["via"] == "web-settings"
    assert path.parent.name == ".control"               # a dot-dir the registry scan ignores
    restart.clear_request(server)
    path.write_text("dropped by hand, any content")
    assert restart.restart_requested(server) is True


@pytest.fixture
def pending(make_routine, tmp_path, monkeypatch):
    """A scheduler with a restart requested, over a clock and live run states the test sets.
    `exits` holds the server each shutdown was handed."""
    make_routine(slug="ticker")
    server = tmp_server(tmp_path, create=False)
    world = SimpleNamespace(server=server, now=100.0, states=[], exits=[], runner=FakeRunner())
    monkeypatch.setattr(sched_mod, "time", SimpleNamespace(monotonic=lambda: world.now))
    monkeypatch.setattr(restart, "trigger_shutdown", world.exits.append)
    world.runner.active_states = lambda: world.states
    world.sched = quiet_scheduler(server, world.runner)
    restart.request(server, via="test")

    async def tick(advance=0.0):
        world.now += advance
        if go_on := await world.sched._tick_once(SimpleNamespace(time=lambda: 0.0)):
            await tick_due(world.sched, routines=["ticker"])
        return go_on
    world.tick = tick
    return world


async def test_a_restart_comes_only_after_a_whole_idle_window(pending):
    """The window starts afresh with every run: two runs with a short gap between them must not
    be cut apart. The exit is handed the server, which is how it leaves the mark the next boot
    reads."""
    window = restart.RESTART_IDLE_S
    pending.states = ["running"]
    assert await pending.tick()
    assert await pending.tick(advance=100 * window)
    pending.states = []
    assert await pending.tick()                         # only starts the window
    assert await pending.tick(advance=window - 1)
    pending.states = ["running"]
    assert await pending.tick(advance=2)
    pending.states = []
    assert await pending.tick()
    assert await pending.tick(advance=window - 1)
    assert pending.exits == [] and pending.runner.draining is False
    assert pending.runner.fired == [("ticker", "schedule")] * 7       # nothing was held back

    assert not await pending.tick(advance=1)
    assert pending.exits == [pending.server]
    assert pending.runner.draining is True                             # refuses a racing fire
    assert restart.restart_requested(pending.server) is False
    assert not await pending.tick()
    assert len(pending.exits) == 1 and len(pending.runner.fired) == 7


async def test_a_run_parked_on_a_person_defers_the_restart_for_as_long_as_it_waits(pending):
    pending.states = ["waiting_user"]
    for _ in range(3):
        assert await pending.tick(advance=1000 * restart.RESTART_IDLE_S)
    assert pending.exits == [] and pending.runner.draining is False
    assert restart.restart_requested(pending.server) is True


async def test_no_request_restarts_nothing_however_idle(pending):
    restart.clear_request(pending.server)
    for _ in range(3):
        assert await pending.tick(advance=1000 * restart.RESTART_IDLE_S)
    assert pending.exits == []
