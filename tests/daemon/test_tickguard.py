"""One bad item never stops a manager's pass, and a pass that dies before any item reaches a
surface: one health event per failure episode, named by the manager, and no exception in the loop.
"""

from __future__ import annotations

import pytest

from helpers import health_events, tmp_server
from rsched.connections import store
from rsched.daemon.lane_chains import LaneRunManager
from rsched.daemon.managers.schedule_once import OneShotManager
from rsched.daemon.managers.triggers import TriggerManager
from rsched.daemon.oauth_refresh import OAuthRefreshManager
from rsched.daemon.tickguard import PassGuard
from rsched.fleet import lane_runs
from rsched.scheduling import schedule_once, triggers
from run_builders import FakeRunner


def _filed(server) -> list[tuple[str, str]]:
    """(routine, detail) of every failed pass or item on the stream."""
    return [(e["routine"], e["detail"])
            for e in health_events(server.routines_home, event="scheduler_tick_error")]


def test_a_failing_pass_is_filed_once_until_one_completes(tmp_path):
    """A cause that stands for an hour is one incident; coming back after a good pass, a new one."""
    server = tmp_server(tmp_path)
    guard = PassGuard(server.routines_home, "test manager")
    for broken, rows in ((True, 1), (True, 1), (False, 1), (True, 2)):
        with guard.tick():                               # nothing escapes into the loop
            if broken:
                raise OSError("the store will not load")
        assert len(_filed(server)) == rows
    routine, detail = _filed(server)[0]
    assert routine == "(daemon)", "a whole pass has no item to name"
    assert "test manager" in detail


@pytest.mark.parametrize(("make", "module", "reader", "name"), [
    (TriggerManager, triggers, "slugs_with_events", "trigger manager"),
    (OneShotManager, schedule_once, "slugs_with_requests", "one-shot manager"),
    (LaneRunManager, lane_runs, "in_flight", "lane-run manager"),
    (lambda server, _runner: OAuthRefreshManager(server), store, "load_connections",
     "oauth refresh manager"),
])
async def test_every_manager_files_a_pass_that_dies_before_any_item(tmp_path, monkeypatch, make,
                                                                    module, reader, name):
    server = tmp_server(tmp_path)
    manager = make(server, FakeRunner())

    def unreadable(*_args):
        raise OSError("unreadable")
    monkeypatch.setattr(module, reader, unreadable)
    for _ in range(2):
        await (manager.tick() if isinstance(manager, OAuthRefreshManager) else manager.tick({}))
    [(routine, detail)] = _filed(server)
    assert routine == "(daemon)" and name in detail


async def test_one_bad_item_is_named_and_the_rest_get_their_turn(tmp_path, monkeypatch):
    server = tmp_server(tmp_path)
    manager = TriggerManager(server, FakeRunner())
    serviced: list[str] = []

    async def service(slug, _info):
        if slug == "aaa-broken":
            raise OSError("an unreadable trigger state file")
        serviced.append(slug)
    monkeypatch.setattr(triggers, "slugs_with_events", lambda _home: ["aaa-broken", "zzz-fine"])
    monkeypatch.setattr(manager, "_service", service)
    await manager.tick({})
    assert serviced == ["zzz-fine"]
    [(routine, _detail)] = _filed(server)
    assert routine == "aaa-broken"
