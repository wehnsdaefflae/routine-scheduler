"""The daemon's one-shot pass: a due request fires once and is consumed, one that must wait stays
armed, one nothing can act on is dropped with its ending recorded, and one that came due while the
daemon was down or paused is skipped and never made up.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from helpers import tmp_server
from once_builders import once_routine
from rsched.core.paths import read_json
from rsched.daemon.events import EventBus
from rsched.daemon.managers import schedule_once as manager_mod
from rsched.daemon.managers.schedule_once import OneShotManager
from rsched.daemon.runner import Runner
from rsched.hooks import store as hookstore
from rsched.messages import inbox as inbox_mod
from rsched.readmodels.hook_activity import next_fires
from rsched.runs import registry
from rsched.scheduling import schedule_once, scheduleproj
from run_builders import FakeRunner


def _up(server, runner):
    """A manager whose daemon was already up when the test armed its requests: one due before the
    process started is a missed fire."""
    manager = OneShotManager(server, runner)
    manager.booted -= timedelta(hours=1)
    return manager


def _arm(server, slug="oneshot", *, reason="x", **ago) -> dict:
    """A request that came due the given time ago."""
    return schedule_once.arm(server.routines_home, slug, fire_at=datetime.now(UTC) - timedelta(**ago),
                             reason=reason, requested_by="x")


async def test_tick_fires_due_injects_reason_and_consumes(tmp_path):
    server = tmp_server(tmp_path)
    d = once_routine(server)
    past = datetime.now(UTC) - timedelta(minutes=1)
    schedule_once.arm(server.routines_home, "oneshot", fire_at=past,
                      reason="wake up and re-check", requested_by="self:1")
    runner = FakeRunner()
    await _up(server, runner).tick(registry.scan(server))
    assert runner.fired == [("oneshot", "schedule_once")]
    msgs = list((d / "inbox").glob("msg-once-*.json"))
    assert len(msgs) == 1
    msg = read_json(msgs[0])
    assert "wake up and re-check" in msg["text"] and msg["via"] == "schedule_once"
    assert schedule_once.pending_requests(server.routines_home, "oneshot") == []
    state = schedule_once.read_state(server.routines_home, "oneshot")
    assert state["fires"] == 1 and state["last_fired"]


async def test_the_wake_up_text_goes_through_the_one_inbox_writer(tmp_path, monkeypatch):
    """Filed under the request's id: a crash between the write and the unlink delivers the same
    file again, never a second message."""
    server = tmp_server(tmp_path)
    d = once_routine(server)
    rec = schedule_once.arm(server.routines_home, "oneshot",
                            fire_at=datetime.now(UTC) - timedelta(minutes=1),
                            reason="wake up", requested_by="self:1")
    filed: list[dict] = []
    real = inbox_mod.file_message

    def spy(routine_dir, text, **kw):
        filed.append({"dir": routine_dir, **kw})
        return real(routine_dir, text, **kw)

    monkeypatch.setattr(inbox_mod, "file_message", spy)
    await _up(server, FakeRunner()).tick(registry.scan(server))
    assert [f["via"] for f in filed] == ["schedule_once"]
    assert filed[0]["name"] == f"once-{rec['id']}" and filed[0]["dir"] == d


@pytest.mark.parametrize("resumed", [False, True])
async def test_a_refused_fire_is_recorded_with_its_own_reason(tmp_path, resumed):
    """The request is consumed all the same, so its ending is the one place that says why no run
    came of it."""
    server = tmp_server(tmp_path)
    d = once_routine(server)
    with (d / "routine.yaml").open("a", encoding="utf-8") as fh:
        fh.write("isolation: vm\n")
    (d / "runs" / "20260717-120000").mkdir(parents=True)
    request = _arm(server, minutes=1)
    manager = _up(server, Runner(server, EventBus()))
    info = registry.scan(server)["oneshot"]
    due = manager._earliest_due("oneshot")
    await manager._fire("oneshot", info.cfg, due, resume_ts="20260717-120000" if resumed else None)
    [ending] = [r for r in hookstore.read_hooks(server.routines_home) if r.id == request["id"]]
    assert "was refused: oneshot is set to run in the virtual machine" in ending.payload["detail"]


async def test_a_fired_one_shot_is_not_due_again(tmp_path):
    """Its ending is a later row about the same id and the arming row is never edited, so a reader
    that asked the raw rows what is due would list every fired one-shot as overdue for good."""
    server = tmp_server(tmp_path)
    once_routine(server)
    fired, waiting = _arm(server, minutes=1), _arm(server, minutes=-30)
    for request in (fired, waiting):
        scheduleproj.record_armed(server.routines_home, request, "oneshot")
    assert [row["overdue"] for row in next_fires(server)] == [True, False]
    runner = FakeRunner()
    manager = _up(server, runner)
    await manager.tick(registry.scan(server))
    runner.active.clear()
    await manager.tick(registry.scan(server))
    assert runner.fired == [("oneshot", "schedule_once")]
    rows = hookstore.read_hooks(server.routines_home)
    assert [r.trigger.get("event") for r in rows if r.id == fired["id"]] == [None, "fired"]
    assert fired["id"] in {r.id for r in scheduleproj.due_before(rows, datetime.now(UTC))}
    assert [row["overdue"] for row in next_fires(server)] == [False]


async def test_tick_leaves_a_not_yet_due_request(tmp_path):
    server = tmp_server(tmp_path)
    once_routine(server)
    future = datetime.now(UTC) + timedelta(hours=1)
    schedule_once.arm(server.routines_home, "oneshot", fire_at=future,
                      reason="later", requested_by="x")
    runner = FakeRunner()
    await OneShotManager(server, runner).tick(registry.scan(server))
    assert runner.fired == []
    assert len(schedule_once.pending_requests(server.routines_home, "oneshot")) == 1


async def test_tick_defers_while_active_and_draining_then_fires(tmp_path):
    server = tmp_server(tmp_path)
    once_routine(server)
    past = datetime.now(UTC) - timedelta(minutes=1)
    schedule_once.arm(server.routines_home, "oneshot", fire_at=past, reason="x",
                      requested_by="x")
    runner = FakeRunner()
    runner.active["routines", "oneshot"] = "20260717-110000"
    mgr = _up(server, runner)
    catalog = registry.scan(server)
    await mgr.tick(catalog)
    assert runner.fired == [] and len(schedule_once.pending_requests(
        server.routines_home, "oneshot")) == 1                 # active → waits, nothing injected
    runner.active.clear()
    runner.draining = True
    await mgr.tick(catalog)
    assert runner.fired == []                                  # drain → still waits
    runner.draining = False
    await mgr.tick(catalog)
    assert runner.fired == [("oneshot", "schedule_once")]      # freed → the ONE fire


@pytest.mark.parametrize("state", ["switched off", "retired"])
async def test_a_request_for_a_routine_that_will_not_run_is_dropped(tmp_path, state):
    """Dropped and not held: a routine that reached its finish line has no later run to take it."""
    server = tmp_server(tmp_path)
    once_routine(server, enabled=state != "switched off")
    _arm(server, minutes=1)
    catalog = registry.scan(server)
    catalog["oneshot"].retired = state == "retired"
    runner = FakeRunner()
    await _up(server, runner).tick(catalog)
    assert runner.fired == []
    assert schedule_once.pending_requests(server.routines_home, "oneshot") == []


async def test_a_dropped_request_ends_on_the_stream(tmp_path):
    """Whatever drops a request — a routine switched off, a file nothing can read — its row ends
    too, or the stream shows a one-shot that will never fire as armed."""
    server = tmp_server(tmp_path)
    home = server.routines_home
    once_routine(server, enabled=False)
    off = schedule_once.arm(home, "oneshot", fire_at=datetime.now(UTC) + timedelta(days=1),
                            reason="x", requested_by="ui")
    once_routine(server, "live")
    schedule_once.arm(home, "live", fire_at=datetime.now(UTC) + timedelta(days=1),
                      reason="x", requested_by="ui")
    schedule_once.request_path(home, "live", "so-torn").write_text("{torn", encoding="utf-8")

    await _up(server, FakeRunner()).tick(registry.scan(server))

    ended = {h.id: h.payload["detail"] for h in hookstore.read_hooks(home)
             if (h.trigger or {}).get("event") == "skipped"}
    assert ended == {off["id"]: "routine missing, switched off or retired",
                     "so-torn": "unreadable request file"}


async def test_a_conversations_one_shot_resumes_its_run(tmp_path):
    """A conversation continues its one run in place, with the reason in its inbox first."""
    server = tmp_server(tmp_path)
    conv_dir = tmp_path / "conversations" / "chatty"
    (conv_dir / "runs" / "20260722-090000").mkdir(parents=True)
    (conv_dir / "inbox").mkdir()
    (conv_dir / "routine.yaml").write_text(
        "slug: chatty\ndescription: test conversation\n", encoding="utf-8")
    server.conversations_home = tmp_path / "conversations"
    runner = FakeRunner()
    mgr = _up(server, runner)
    schedule_once.arm(server.routines_home, "conv--chatty",
                      fire_at=datetime.now(UTC) - timedelta(seconds=1),
                      reason="wake up", requested_by="chatty:20260722-090000")
    await mgr.tick({})
    assert runner.resumed == [("chatty", "20260722-090000", "schedule_once")]
    assert runner.fired == []
    msgs = list((conv_dir / "inbox").glob("msg-once-*.json"))
    assert len(msgs) == 1 and "wake up" in msgs[0].read_text(encoding="utf-8")
    assert schedule_once.pending_requests(server.routines_home, "conv--chatty") == []


# ---- missed ---------------------------------------------------------------------------------


@pytest.fixture
def filed(monkeypatch):
    """The health events the manager files."""
    events: list[dict] = []
    monkeypatch.setattr(manager_mod, "log_health_event",
                        lambda _home, event, **kw: events.append({"event": event, **kw}))
    return events


async def test_a_request_due_while_the_daemon_was_down_is_skipped(tmp_path, filed):
    server = tmp_server(tmp_path)
    once_routine(server)
    _arm(server, days=30)
    await OneShotManager(server, runner := FakeRunner()).tick(registry.scan(server))
    assert runner.fired == []
    assert schedule_once.pending_requests(server.routines_home, "oneshot") == []
    assert [(f["event"], f["reason"]) for f in filed] == [("oneshot_skipped", "down")]


async def test_a_request_due_while_paused_is_skipped_and_a_later_one_kept(tmp_path, filed):
    server = tmp_server(tmp_path)
    once_routine(server)
    manager = _up(server, runner := FakeRunner())
    _arm(server, minutes=5)
    later = _arm(server, hours=-2)
    await manager.tick(registry.scan(server), paused=True)
    await manager.tick(registry.scan(server))              # and the pause lifting makes up nothing
    assert runner.fired == []
    [left] = schedule_once.pending_requests(server.routines_home, "oneshot")
    assert schedule_once.read_request(left)["id"] == later["id"]
    assert [f["reason"] for f in filed] == ["paused"]
