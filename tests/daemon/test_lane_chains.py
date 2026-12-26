"""A lane's chain: its members fire once each, in the lane's order, never two at a time; the
failure policy decides what an ending does to the rest; and the row the chain leaves on the
health stream, its only durable record, adds up.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from helpers import health_events, tmp_server
from lane_builders import lane_routine, m
from rsched.daemon import restart
from rsched.daemon.lane_chains import LaneRunManager, chain_detail
from rsched.fleet import lane_runs, lanes
from rsched.runs import registry
from run_builders import FakeRunner, mk_run


@pytest.fixture
def chain(tmp_path):
    """Arm a chain over these members and hand back what drives it. A member spelled `x:off` is
    switched off, `x:gone` names no routine."""
    def armed(*members, on_failure="stop", name="G"):
        server = tmp_server(tmp_path)
        dirs = {}
        for member in members:
            slug, _, kind = member.partition(":")
            if kind != "gone":
                dirs[slug] = lane_routine(server, slug, enabled=kind != "off")
        home = server.routines_home
        lane = lanes.create(home, name=name, on_failure=on_failure,
                            members=[m(member.partition(":")[0]) for member in members])
        lane_runs.arm(home, lane, default_on_failure="stop")
        runner = FakeRunner()
        manager, catalog = LaneRunManager(server, runner), registry.scan(server)

        async def tick(times=1):
            for _ in range(times):
                await manager.tick(catalog)

        async def end(slug, outcome="ok", state="finished"):
            """The run in flight ends, and one tick collects it."""
            mk_run(dirs[slug], runner.ts, state, outcome=outcome)
            runner.active.clear()
            await tick()
        return SimpleNamespace(
            server=server, runner=runner, dirs=dirs, lane=lane, tick=tick, end=end,
            fired=lambda: [slug for slug, _ in runner.fired],
            rec=lambda: lane_runs.read(home, lane["id"]),
            events=lambda event: health_events(home, event=event))
    return armed


# ---- the in-flight store --------------------------------------------------------------------


@pytest.mark.parametrize(("own", "resolved"), [(None, "continue"), ("stop", "stop")])
def test_arming_snapshots_the_members_and_resolves_the_policy(tmp_path, own, resolved):
    lane = lanes.create(tmp_path, name="Morning", members=[m("a"), m("b")], on_failure=own)
    rec = lane_runs.arm(tmp_path, lane, default_on_failure="continue", armed_by="ui")
    assert rec["members"] == [m("a"), m("b")]
    assert rec["on_failure"] == resolved
    assert (rec["cursor"], rec["current_run"], rec["status"]) == (0, None, "pending")
    assert rec["id"].startswith("lr-") and rec["armed_by"] == "ui"


def test_a_lane_has_one_chain_in_flight_at_a_time(tmp_path):
    lane = lanes.create(tmp_path, name="G", members=[m("a")])
    assert lane_runs.arm(tmp_path, lane, default_on_failure="stop") is not None
    assert lane_runs.arm(tmp_path, lane, default_on_failure="stop") is None
    assert len(lane_runs.in_flight(tmp_path)) == 1
    assert lane_runs.remove(tmp_path, lane["id"]) is True
    assert lane_runs.remove(tmp_path, lane["id"]) is False
    assert lane_runs.in_flight(tmp_path) == []


# ---- the advance ----------------------------------------------------------------------------


async def test_members_fire_once_each_in_order_and_never_two_at_a_time(chain):
    """The lane's order, not the alphabet's. While a member runs, no number of ticks fires the
    next; `lane` is the reason an activity stream shows for a chained run."""
    c = chain("b", "c", "a")
    for done, slug in enumerate(["b", "c", "a"]):
        await c.tick()
        assert c.runner.fired[done:] == [(slug, "lane")]
        rec = c.rec()
        assert (rec["current_run"], rec["status"]) == (f"{slug}:{c.runner.ts}", "running")
        mk_run(c.dirs[slug], c.runner.ts, "running")
        await c.tick(3)
        assert len(c.runner.fired) == done + 1
        await c.end(slug)
        if slug != "a":
            rec = c.rec()
            assert (rec["cursor"], rec["current_run"]) == (done + 1, None)
            assert rec["log"][-1] == {"slug": slug, "run_id": f"{slug}:{c.runner.ts}",
                                      "state": "finished", "outcome": "ok"}
    assert c.rec() is None
    await c.tick()
    assert c.fired() == ["b", "c", "a"]


@pytest.mark.parametrize(("state", "outcome", "policy", "goes_on"), [
    ("failed", "failed", "stop", False),
    ("finished", "failed", "stop", False),
    ("finished", "partial", "stop", False),       # a budget ran out: finished, but not ok
    ("finished", "skipped", "stop", True),        # its run gate had no work for it
    ("failed", "failed", "continue", True),
])
async def test_what_a_members_ending_does_to_the_rest(chain, state, outcome, policy, goes_on):
    c = chain("a", "b", on_failure=policy)
    await c.tick()
    await c.end("a", outcome=outcome, state=state)
    await c.tick()
    assert c.fired() == (["a", "b"] if goes_on else ["a"])
    if goes_on:
        await c.end("b")
        assert len(c.events("lane_chain_done")) == 1
        assert c.events("lane_chain_stopped") == []
    else:
        [event] = c.events("lane_chain_stopped")
        assert "1 not-ok (a), 1 not reached," in event["detail"]
        assert c.events("lane_chain_done") == []
    assert c.rec() is None


async def test_a_member_that_is_no_routine_is_passed_over_on_the_record(chain):
    c = chain("ghost:gone", "a", on_failure="continue")
    await c.tick()
    [event] = c.events("lane_chain_member_skipped")
    assert (event["routine"], event["run_id"]) == ("ghost", "")
    assert "chain continues" in event["detail"]
    assert c.rec()["log"][0]["outcome"] == "failed"
    await c.tick()
    assert c.fired() == ["a"]


async def test_a_lane_of_nothing_that_can_run_ends_without_a_fire(chain):
    c = chain("ghost:gone", "off:off", on_failure="continue")
    await c.tick(3)
    assert c.fired() == []
    assert c.rec() is None


async def test_a_member_already_running_for_another_reason_is_waited_for(chain):
    """Somebody clicked "run now": firing over that run would be refused, and passing the member
    over would drop its turn in the lane."""
    c = chain("a")
    c.runner.active["routines", "a"] = "20260717-120000"
    await c.tick(2)
    assert c.fired() == [] and c.rec()["cursor"] == 0
    c.runner.active.clear()
    await c.tick()
    assert c.fired() == ["a"]


async def test_a_run_without_a_status_is_waited_for_while_it_lives_and_failed_once_it_is_gone(chain):
    c = chain("a", "b")
    await c.tick(3)
    assert c.rec()["current_run"] == f"a:{c.runner.ts}"
    c.runner.active.clear()
    await c.tick(2)
    assert c.fired() == ["a"] and c.rec() is None
    assert len(c.events("lane_chain_stopped")) == 1


async def test_a_draining_daemon_fires_no_member(chain):
    c = chain("a")
    c.runner.draining = True
    await c.tick()
    assert c.fired() == [] and c.rec()["current_run"] is None


async def test_a_pending_restart_holds_the_next_member_while_nothing_runs(chain):
    """The gap between two members is shorter than the quiet window a restart waits for, so
    back-to-back chains would hold it off for hours."""
    c = chain("a", "b")
    await c.tick()
    await c.end("a")
    restart.request(c.server, via="test")
    await c.tick(3)
    assert c.fired() == ["a"]
    assert (c.rec()["current_run"], c.rec()["cursor"]) == (None, 1)
    restart.clear_request(c.server)
    await c.tick()
    assert c.fired() == ["a", "b"]


async def test_a_pending_restart_holds_no_member_while_another_run_is_active(chain):
    """That run already holds the restart off, with no deadline when it is parked on a person:
    holding the chain too would stall it behind the same wait."""
    c = chain("a")
    c.runner.active["routines", "someone-else"] = c.runner.ts
    restart.request(c.server, via="test")
    await c.tick()
    assert c.fired() == ["a"]


# ---- the chain's row on the health stream ---------------------------------------------------

_FIGURES = re.compile(r": (\d+) of (\d+) members ran(?:, (\d+) skipped \([^)]*\))?, (\d+) not-ok"
                      r"(?: \([^)]*\))?(?:, (\d+) not reached)?, armed_by=")


def _figures(detail: str, *, missing: int = 0) -> dict:
    """The row's figures, once every member is accounted for exactly once."""
    hit = _FIGURES.search(detail)
    assert hit, detail
    ran, members, skipped, not_ok, unreached = (int(g or 0) for g in hit.groups())
    assert members == ran + skipped + missing + unreached, detail
    assert 0 <= not_ok - missing <= ran, detail
    return {"ran": ran, "members": members, "skipped": skipped, "not_ok": not_ok,
            "unreached": unreached}


async def test_a_member_switched_off_is_a_skip_neither_a_run_nor_a_failure(chain):
    """The row is a lane's daily heartbeat and the first line an audit reads: a routine somebody
    switched off must not make it read as failing every day."""
    c = chain("a", "off1:off", "b", "off2:off", "c", on_failure="continue", name="Daily")
    await c.tick()
    await c.end("a")
    await c.tick(2)
    await c.end("b", outcome="failed")
    await c.tick(2)
    await c.end("c")
    [event] = c.events("lane_chain_done")
    assert event["routine"] == c.lane["id"] and event["run_id"].startswith("lr-")
    assert "Daily: 3 of 5 members ran, 2 skipped (off1, off2), 1 not-ok (b), armed_by=ui" \
        in event["detail"]
    assert _figures(event["detail"]) == {"ran": 3, "members": 5, "skipped": 2, "not_ok": 1,
                                         "unreached": 0}


def test_a_stopped_chain_names_what_it_never_reached():
    rec = {"name": "G", "members": [m("a"), m("b"), m("c")], "armed_by": "schedule",
           "created": "2026-11-01T09:00:00+01:00"}
    detail = chain_detail(rec, [{"slug": "a", "run_id": "a:20261101-090000",
                                 "outcome": "failed"}])
    assert detail.startswith("G: 1 of 3 members ran, 1 not-ok (a), 2 not reached, armed_by=")
    _figures(detail)


def test_a_missing_member_is_not_ok_without_being_a_run():
    rec = {"name": "G", "members": [m("ghost"), m("a")], "armed_by": "ui", "created": "t"}
    detail = chain_detail(rec, [
        {"slug": "ghost", "run_id": None, "outcome": "failed"},
        {"slug": "a", "run_id": "a:20261101-090000", "outcome": "ok"}])
    assert detail == "G: 1 of 2 members ran, 1 not-ok (ghost), armed_by=ui, armed t"
    _figures(detail, missing=1)


def test_an_empty_lane_reads_as_nothing_ran():
    """An empty scheduled lane still writes its row."""
    detail = chain_detail({"name": "E", "members": [], "created": "t"}, [])
    assert detail == "E: 0 of 0 members ran, 0 not-ok, armed_by=?, armed t"
