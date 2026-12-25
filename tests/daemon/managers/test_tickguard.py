"""tickguard.PassGuard — a manager's pass that dies BEFORE any item reaches a surface. `ItemGuard`
is keyed per item and cleared when that key next succeeds, so a failure earlier than any item (an
unreadable store, a provider lookup that throws, a loader that cannot parse a record) has no key
to be filed under; each manager wrapped its whole tick in `except Exception: log.exception(...)`
instead, which is a log line nobody reads repeating every tick. These pin the one row per failure
episode, its clearing by the next COMPLETED pass, and that the per-item isolation still holds
inside the new wrapper.
"""

from __future__ import annotations

import pytest

from helpers import tmp_server
from rsched.connections import store
from rsched.daemon.lane_chains import LaneRunManager
from rsched.daemon.managers.schedule_once import OneShotManager
from rsched.daemon.managers.triggers import TriggerManager
from rsched.daemon.oauth_refresh import OAuthRefreshManager
from rsched.daemon.tickguard import PassGuard
from rsched.fleet import lane_runs as lane_runs_mod
from rsched.health.stream import HEALTH_EVENTS_FILE
from rsched.scheduling import schedule_once as schedule_once_mod
from rsched.scheduling import triggers as triggers_mod


def _health(server) -> str:
    path = server.routines_home / ".control" / HEALTH_EVENTS_FILE
    return path.read_text("utf-8") if path.is_file() else ""


def _rows(server) -> int:
    return _health(server).count('"scheduler_tick_error"')


# -- the guard itself -------------------------------------------------------------------------


def test_a_pass_that_raises_is_filed_once_and_names_the_manager(tmp_path):
    """One row per failure EPISODE, not one per five-second tick: a cause that stands for an
    hour would otherwise write seven hundred rows about one unreadable file."""
    server = tmp_server(tmp_path)
    guard = PassGuard(server.routines_home, "test manager")
    for _ in range(3):
        with guard.tick():
            raise OSError("the store will not load")
    assert _rows(server) == 1, "once until a pass completes, not once per pass"
    stream = _health(server)
    assert '"routine": "(daemon)"' in stream, "a whole pass has no item key — the daemon owns it"
    assert "test manager" in stream


def test_a_completed_pass_clears_the_filing_so_a_recurrence_is_a_new_row(tmp_path):
    """A latch that never cleared would hide every recurrence after the first — the same rule
    `ItemGuard` applies to an item that next succeeds."""
    server = tmp_server(tmp_path)
    guard = PassGuard(server.routines_home, "test manager")
    with guard.tick():
        raise OSError("boom")
    assert _rows(server) == 1
    with guard.tick():
        pass                                        # a pass that COMPLETES clears the memory
    assert _rows(server) == 1, "a good pass files nothing"
    with guard.tick():
        raise OSError("boom again")
    assert _rows(server) == 2, "after a good pass the next failure is a new incident"


def test_the_guard_never_lets_the_failure_reach_the_scheduler_loop(tmp_path):
    """A tick that raised into the loop would stop scheduling for good — the whole reason the
    bare `except Exception` was there."""
    server = tmp_server(tmp_path)
    guard = PassGuard(server.routines_home, "test manager")
    with guard.tick():                              # no pytest.raises: nothing escapes
        raise RuntimeError("a bug in the pass body")
    assert _rows(server) == 1


# -- the managers -----------------------------------------------------------------------------


async def test_the_trigger_manager_files_a_pass_that_dies_before_any_routine(tmp_path,
                                                                            monkeypatch):
    """`slugs_with_events` reads the spool directory: it raising is the whole pass gone with no
    slug to name it."""
    server = tmp_server(tmp_path)
    mgr = TriggerManager(server, _FakeRunner())
    monkeypatch.setattr(triggers_mod, "slugs_with_events",
                        lambda home: (_ for _ in ()).throw(OSError("unreadable spool")))
    await mgr.tick({})
    await mgr.tick({})
    assert _rows(server) == 1
    stream = _health(server)
    assert "trigger manager" in stream and '"routine": "(daemon)"' in stream


async def test_the_one_shot_manager_files_a_pass_that_dies_before_any_request(tmp_path,
                                                                             monkeypatch):
    server = tmp_server(tmp_path)
    mgr = OneShotManager(server, _FakeRunner())
    monkeypatch.setattr(schedule_once_mod, "slugs_with_requests",
                        lambda home: (_ for _ in ()).throw(OSError("unreadable spool")))
    await mgr.tick({})
    await mgr.tick({})
    assert _rows(server) == 1
    assert "one-shot manager" in _health(server)


async def test_the_lane_run_manager_files_a_pass_that_dies_before_any_chain(tmp_path, monkeypatch):
    """Every armed lane stands still while the in-flight dir cannot be listed, and no chain is
    there to name it."""
    server = tmp_server(tmp_path)
    mgr = LaneRunManager(server, _FakeRunner())
    monkeypatch.setattr(lane_runs_mod, "in_flight",
                        lambda home: (_ for _ in ()).throw(OSError("unreadable lane-runs dir")))
    await mgr.tick({})
    await mgr.tick({})
    assert _rows(server) == 1
    stream = _health(server)
    assert "lane-run manager" in stream and '"routine": "(daemon)"' in stream


async def test_the_oauth_refresh_manager_files_a_pass_that_dies_before_any_connection(
        tmp_path, monkeypatch):
    """An unreadable connection store or a `get_provider` that throws kills the pass in the
    worker thread, where the bare except turned it into a log line."""
    server = tmp_server(tmp_path)
    mgr = OAuthRefreshManager(server)
    monkeypatch.setattr(store, "load_connections",
                        lambda: (_ for _ in ()).throw(OSError("unreadable connection store")))
    await mgr.tick()
    await mgr.tick()
    assert _rows(server) == 1
    assert "oauth refresh manager" in _health(server)


async def test_a_completed_manager_pass_clears_the_filing(tmp_path, monkeypatch):
    """The clearing, driven through a real manager rather than the guard alone: the next pass
    that completes resets it, so the recurrence after it is filed again."""
    server = tmp_server(tmp_path)
    mgr = TriggerManager(server, _FakeRunner())
    broken = {"on": True}

    def slugs(home):
        if broken["on"]:
            raise OSError("unreadable spool")
        return []

    monkeypatch.setattr(triggers_mod, "slugs_with_events", slugs)
    await mgr.tick({})
    assert _rows(server) == 1
    broken["on"] = False
    await mgr.tick({})                              # completes — clears
    broken["on"] = True
    await mgr.tick({})
    assert _rows(server) == 2


# -- the per-item isolation must not regress --------------------------------------------------


async def test_one_bad_item_is_still_filed_per_item_inside_the_pass_guard(tmp_path,
                                                                         monkeypatch):
    """The pass guard wraps the loop the ItemGuard sits inside, so an item that raises must
    still be contained and named by its own key — not reported as a dead pass."""
    server = tmp_server(tmp_path)
    mgr = TriggerManager(server, _FakeRunner())
    serviced: list[str] = []

    async def service(slug, info):
        if slug == "aaa-broken":
            raise OSError("an unreadable trigger state file")
        serviced.append(slug)

    monkeypatch.setattr(triggers_mod, "slugs_with_events",
                        lambda home: ["aaa-broken", "zzz-fine"])
    monkeypatch.setattr(mgr, "_service", service)
    await mgr.tick({})
    assert serviced == ["zzz-fine"], "the rest of the pass must still get its turn"
    stream = _health(server)
    assert stream.count('"scheduler_tick_error"') == 1
    assert "aaa-broken" in stream
    assert '"routine": "(daemon)"' not in stream, "an item failure is not a dead pass"


class _FakeRunner:
    """The two attributes these passes touch — conftest.FakeRunner is for tests that fire."""

    draining = False

    @staticmethod
    def is_active(*_home_and_slug: str) -> bool:
        return False


def test_the_managers_all_carry_a_pass_guard(tmp_path):
    """One filing per manager, all four together: fixing one would diverge from the house
    pattern they deliberately share."""
    server = tmp_server(tmp_path)
    runner = _FakeRunner()
    managers = (TriggerManager(server, runner), OneShotManager(server, runner),
                LaneRunManager(server, runner), OAuthRefreshManager(server))
    assert [type(m.pass_guard) for m in managers] == [PassGuard] * 4
    assert len({m.pass_guard.manager for m in managers}) == 4, "each names itself in the row"


if __name__ == "__main__":        # pragma: no cover
    raise SystemExit(pytest.main([__file__]))
