"""One-shot time trigger (schedule_run): parse_fire_at, the request spool, the OneShotManager
fire/consume/defer/drop passes, the schedule_run action gate + engine handler, and the web
endpoints. FakeRunner mirrors tests/daemon/managers/test_triggers.py — on-disk fixtures, asyncio_mode=auto."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from helpers import tmp_server
from once_builders import _routine
from rsched.core.paths import read_json
from rsched.daemon.managers.schedule_once import OneShotManager
from rsched.engine.actions.outbound import handle_schedule_run
from rsched.engine.actions.validate import validate_action
from rsched.hooks import store as hookstore
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.runs import registry
from rsched.scheduling import schedule_once
from run_builders import FakeRunner


def _loop(server, *, run_id="run:1", slug="runner-r", dir_=None):
    ctx = SimpleNamespace(server=SimpleNamespace(routines_home=server.routines_home),
                          routine=SimpleNamespace(slug=slug,
                                                  dir=dir_ or server.routines_home / slug),
                          run_id=run_id)
    return SimpleNamespace(ctx=ctx)


# -- parse_fire_at ----------------------------------------------------------------------


def _up(server, runner):
    """A manager whose daemon was already UP when the test armed its requests: one due before
    the process started is a MISSED fire and is skipped (D237), which these tests are not about."""
    manager = OneShotManager(server, runner)
    manager.booted -= timedelta(hours=1)
    return manager


def test_parse_fire_at_relative_and_absolute():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    assert schedule_once.parse_fire_at("+3d", now) == now + timedelta(days=3)
    assert schedule_once.parse_fire_at("+2h", now) == now + timedelta(hours=2)
    assert schedule_once.parse_fire_at("+30m", now) == now + timedelta(minutes=30)
    assert schedule_once.parse_fire_at("+45s", now) == now + timedelta(seconds=45)
    assert schedule_once.parse_fire_at("2026-06-01T03:00:00+00:00", now) == \
        datetime(2026, 6, 1, 3, tzinfo=UTC)
    naive = schedule_once.parse_fire_at("2026-06-01T03:00:00", now)   # naive read as UTC
    assert naive == datetime(2026, 6, 1, 3, tzinfo=UTC) and naive.tzinfo == UTC


def test_parse_fire_at_rejects_past_bad_and_far():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    for bad in ["", "yesterday", "+3x", "2020-01-01T00:00:00+00:00", "+400d"]:
        with pytest.raises(ValueError):
            schedule_once.parse_fire_at(bad, now)


@pytest.mark.parametrize("spec", ["+99999999999d", "+999999999d",
                                  "0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-05:00"])
def test_parse_fire_at_an_out_of_range_spec_is_a_value_error(spec):
    """Both callers surface ValueError (the web route as a 422, the engine as a `bad_fire_at`
    observation). An offset or instant past what a datetime can hold raised OverflowError
    instead, which neither catches — a typo'd `+99999999999d` ended the whole run."""
    with pytest.raises(ValueError, match="out of range"):
        schedule_once.parse_fire_at(spec, datetime(2026, 1, 1, tzinfo=UTC))


def test_handle_schedule_run_reports_an_out_of_range_fire_at(tmp_path):
    server = tmp_server(tmp_path)
    _routine(server, "tgt")
    obs = handle_schedule_run(_loop(server), {"target": "tgt", "fire_at": "+99999999999d"})
    assert "out of range" in obs["bad_fire_at"]
    assert schedule_once.pending_requests(server.routines_home, "tgt") == []


# -- the request spool ------------------------------------------------------------------


def test_spool_roundtrip_and_cancel(tmp_path):
    server = tmp_server(tmp_path)
    home = server.routines_home
    assert schedule_once.pending_requests(home, "oneshot") == []
    assert schedule_once.slugs_with_requests(home) == []
    r1 = schedule_once.arm(home, "oneshot", fire_at=datetime(2026, 6, 1, tzinfo=UTC),
                           reason="a", requested_by="ui")
    r2 = schedule_once.arm(home, "oneshot", fire_at=datetime(2026, 6, 2, tzinfo=UTC),
                           reason="b", requested_by="x:1")
    assert r1["id"].startswith("so-")
    assert len(schedule_once.pending_requests(home, "oneshot")) == 2
    assert schedule_once.slugs_with_requests(home) == ["oneshot"]
    desc = schedule_once.describe(home, "oneshot")
    assert len(desc["armed"]) == 2 and desc["fires"] == 0
    assert desc["armed"][0]["fire_at"] <= desc["armed"][1]["fire_at"]   # sorted by fire_at
    assert schedule_once.cancel(home, "oneshot", r1["id"]) == [r1["id"]]
    assert schedule_once.cancel(home, "oneshot", "so-nope") == []       # idempotent miss
    assert len(schedule_once.pending_requests(home, "oneshot")) == 1
    assert schedule_once.cancel(home, "oneshot") == [r2["id"]]          # cancel ALL remaining
    assert schedule_once.pending_requests(home, "oneshot") == []


# -- the manager ------------------------------------------------------------------------


async def test_tick_fires_due_injects_reason_and_consumes(tmp_path):
    server = tmp_server(tmp_path)
    d = _routine(server)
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
    # auto-deactivate = consume: the armed file is gone; the ledger records the fire
    assert schedule_once.pending_requests(server.routines_home, "oneshot") == []
    state = schedule_once.read_state(server.routines_home, "oneshot")
    assert state["fires"] == 1 and state["last_fired"]


async def test_the_wake_up_text_goes_through_the_one_inbox_writer(tmp_path, monkeypatch):
    """F499: `messages.inbox.file_message` is the ONE writer of the msg-* shape, and `name=`
    exists for exactly the channels whose filename is a KEY (`once-<id>` is an idempotency
    key — a crash between the write and the unlink must re-deliver the same file, not queue
    a second). This manager hand-rolled the filename beside that writer."""
    from rsched.messages import inbox as inbox_mod

    server = tmp_server(tmp_path)
    d = _routine(server)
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


async def test_tick_leaves_a_not_yet_due_request(tmp_path):
    server = tmp_server(tmp_path)
    _routine(server)
    future = datetime.now(UTC) + timedelta(hours=1)
    schedule_once.arm(server.routines_home, "oneshot", fire_at=future,
                      reason="later", requested_by="x")
    runner = FakeRunner()
    await OneShotManager(server, runner).tick(registry.scan(server))
    assert runner.fired == []
    assert len(schedule_once.pending_requests(server.routines_home, "oneshot")) == 1


async def test_tick_defers_while_active_and_draining_then_fires(tmp_path):
    server = tmp_server(tmp_path)
    _routine(server)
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


async def test_tick_drops_request_for_disabled_routine(tmp_path):
    server = tmp_server(tmp_path)
    _routine(server, enabled=False)
    past = datetime.now(UTC) - timedelta(minutes=1)
    schedule_once.arm(server.routines_home, "oneshot", fire_at=past, reason="x",
                      requested_by="x")
    runner = FakeRunner()
    await OneShotManager(server, runner).tick(registry.scan(server))
    assert runner.fired == []
    assert schedule_once.pending_requests(server.routines_home, "oneshot") == []   # dropped


async def test_a_dropped_request_ends_on_the_stream(tmp_path):
    """Whatever drops a request — a routine switched off, a file nothing can read — its row ends
    too, or the stream shows a one-shot that will never fire as armed."""
    server = tmp_server(tmp_path)
    home = server.routines_home
    _routine(server, enabled=False)
    off = schedule_once.arm(home, "oneshot", fire_at=datetime.now(UTC) + timedelta(days=1),
                            reason="x", requested_by="ui")
    _routine(server, "live")
    schedule_once.arm(home, "live", fire_at=datetime.now(UTC) + timedelta(days=1),
                      reason="x", requested_by="ui")
    schedule_once.request_path(home, "live", "so-torn").write_text("{torn", encoding="utf-8")

    await _up(server, FakeRunner()).tick(registry.scan(server))

    ended = {h.id: h.payload["detail"] for h in hookstore.read_hooks(home)
             if (h.trigger or {}).get("event") == "skipped"}
    assert ended == {off["id"]: "routine missing, switched off or retired",
                     "so-torn": "unreadable request file"}


async def test_tick_drops_request_for_a_retired_routine(tmp_path):
    """A routine that met its own final goal is DONE, and `retired` was honoured by the
    schedule and the lane chain only — so an earlier run's `schedule_run` still fired it,
    spending a run to re-assert a met goal and re-file the retirement proposal that is
    already waiting on the Decisions page. The request is dropped, not held: a retired
    routine has no later run that would consume it."""
    server = tmp_server(tmp_path)
    _routine(server)
    past = datetime.now(UTC) - timedelta(minutes=1)
    schedule_once.arm(server.routines_home, "oneshot", fire_at=past, reason="x",
                      requested_by="x")
    catalog = registry.scan(server)
    catalog["oneshot"].retired = True
    runner = FakeRunner()
    await OneShotManager(server, runner).tick(catalog)
    assert runner.fired == []
    assert schedule_once.pending_requests(server.routines_home, "oneshot") == []


# -- the schedule_run action: schema + capability gate ----------------------------------


def test_validate_action_schedule_run():
    ok = {"say": "s", "kind": "schedule_run", "target": "r", "fire_at": "+3d", "reason": "go"}
    assert validate_action(ok) == []
    # cancel needs no fire_at / reason
    assert validate_action({"say": "s", "kind": "schedule_run", "target": "r",
                            "cancel": True}) == []
    assert validate_action({"say": "s", "kind": "schedule_run", "target": "r",
                            "fire_at": "+3d"})                        # missing reason
    assert validate_action({"say": "s", "kind": "schedule_run", "target": "Not A Slug",
                            "fire_at": "+3d", "reason": "g"})         # target not a slug
    assert validate_action({"say": "s", "kind": "schedule_run", "fire_at": "+3d",
                            "reason": "g"})                          # missing target


def test_schedule_run_capability_gate():
    obj = {"say": "s", "kind": "schedule_run", "target": "r", "fire_at": "+3d", "reason": "g"}
    assert validate_action(obj, grants=GrantPolicy(actions=frozenset({"schedule_run"}))) == []
    denial = validate_action(obj, grants=GrantPolicy(actions=frozenset()))
    assert denial and any("scheduling" in p.lower() for p in denial)


# -- the engine handler -----------------------------------------------------------------


def test_handle_schedule_run_arms_then_cancels(tmp_path):
    server = tmp_server(tmp_path)
    _routine(server, slug="target-r")
    loop = _loop(server, run_id="self-audit:20260719-103133")
    obs = handle_schedule_run(loop, {"target": "target-r", "fire_at": "+3d",
                                     "reason": "re-check"})
    assert obs["armed"].startswith("so-")
    armed = schedule_once.pending_requests(server.routines_home, "target-r")
    assert len(armed) == 1
    rec = schedule_once.read_request(armed[0])
    assert rec["requested_by"] == "self-audit:20260719-103133" and rec["reason"] == "re-check"
    obs2 = handle_schedule_run(loop, {"target": "target-r", "cancel": True,
                                      "id": obs["armed"]})
    assert obs2["cancelled"] == 1
    assert schedule_once.pending_requests(server.routines_home, "target-r") == []


def test_handle_schedule_run_unknown_target_and_bad_fire_at(tmp_path):
    server = tmp_server(tmp_path)
    _routine(server, slug="target-r")
    loop = _loop(server)
    ghost = handle_schedule_run(loop, {"target": "ghost", "fire_at": "+3d",
                                       "reason": "g"})
    assert ghost["unknown_target"]
    # discoverability (the train-seat friction): the valid sibling slugs come back so a
    # scheduling routine isn't left blind-guessing a slug.
    assert "target-r" in ghost["valid_targets"]
    # a near-miss slug yields a close-match suggestion
    near = handle_schedule_run(loop, {"target": "target-x", "fire_at": "+3d",
                                      "reason": "g"})
    assert near["unknown_target"] and "target-r" in near["suggestions"]
    bad = handle_schedule_run(loop, {"target": "target-r", "fire_at": "yesterday",
                                     "reason": "g"})
    assert "bad_fire_at" in bad
    assert schedule_once.pending_requests(server.routines_home, "target-r") == []


def test_cancelling_every_one_shot_ends_each_on_the_stream(tmp_path):
    """A cancel without an id removes them all, and each is owed its own ending: a row that never
    ends reads as still armed wherever the stream is folded."""
    server = tmp_server(tmp_path)
    _routine(server, "target-r")
    loop = _loop(server)
    armed = {handle_schedule_run(loop, {"target": "target-r", "fire_at": when, "reason": "x"})[
        "armed"] for when in ("+1d", "+2d")}

    obs = handle_schedule_run(loop, {"target": "target-r", "cancel": True})

    assert obs["cancelled"] == 2
    ended = {h.id for h in hookstore.read_hooks(server.routines_home)
             if (h.trigger or {}).get("event") == "cancelled"}
    assert ended == armed


# -- the web endpoints ------------------------------------------------------------------


@pytest.fixture
def sched_client(api_client, make_routine):
    make_routine(slug="weekly")
    return api_client


def test_api_arm_list_cancel(sched_client):
    c, _ = sched_client
    r = c.post("/api/routines/weekly/schedule-once", json={"fire_at": "+3d", "reason": "check"})
    assert r.status_code == 201
    oid = r.json()["one_shot"]["id"]
    lst = c.get("/api/routines/weekly/schedule-once").json()
    assert len(lst["armed"]) == 1 and lst["armed"][0]["id"] == oid
    assert c.delete(f"/api/routines/weekly/schedule-once/{oid}").status_code == 200
    assert c.get("/api/routines/weekly/schedule-once").json()["armed"] == []


def test_api_arm_rejects_bad_fire_at_and_unknown_routine(sched_client):
    c, _ = sched_client
    assert c.post("/api/routines/weekly/schedule-once",
                  json={"fire_at": "nope", "reason": "x"}).status_code == 422
    assert c.post("/api/routines/ghost/schedule-once",
                  json={"fire_at": "+1d", "reason": "x"}).status_code == 404
    assert c.delete("/api/routines/weekly/schedule-once/so-nope").status_code == 404


def test_api_week_surfaces_armed_one_shots(sched_client):
    """An armed one-shot appears as a point in the dashboard week strip (its own field)."""
    c, tmp = sched_client
    home = tmp / "routines"
    fire = datetime.now(UTC) + timedelta(days=2)
    schedule_once.arm(home, "weekly", fire_at=fire, reason="x", requested_by="ui")
    entry = next(r for r in c.get("/api/schedule/week").json()["routines"]
                 if r["slug"] == "weekly")
    assert entry["one_shots"] and entry["one_shots"][0][:10] == fire.date().isoformat()
    # a one-shot far outside the window is not surfaced
    schedule_once.cancel(home, "weekly")
    schedule_once.arm(home, "weekly", fire_at=datetime.now(UTC) + timedelta(days=300),
                      reason="far", requested_by="ui")
    entry = next(r for r in c.get("/api/schedule/week").json()["routines"]
                 if r["slug"] == "weekly")
    assert entry["one_shots"] == []


def test_handle_schedule_run_conversation_self_target(tmp_path):
    """A conversation may always self-target (the schema promises it): its spool entry is
    namespaced conv--<slug> so a same-named routine can never be mis-fired."""
    server = tmp_server(tmp_path)
    conv_dir = tmp_path / "conversations" / "chatty"
    conv_dir.mkdir(parents=True)
    (conv_dir / "routine.yaml").write_text("slug: chatty\n", encoding="utf-8")
    loop = _loop(server, run_id="chatty:20260722-101010", slug="chatty", dir_=conv_dir)
    obs = handle_schedule_run(loop, {"target": "chatty", "fire_at": "+2h",
                                     "reason": "remind me"})
    assert obs.get("armed", "").startswith("so-")
    assert schedule_once.pending_requests(server.routines_home, "conv--chatty")
    assert not schedule_once.pending_requests(server.routines_home, "chatty")
    # cancel routes to the same namespaced spool
    obs2 = handle_schedule_run(loop, {"target": "chatty", "cancel": True})
    assert obs2["cancelled"] == 1


async def test_manager_wakes_conversation_by_resume(tmp_path):
    """A due conv-- one-shot resumes the conversation's latest run (finish-per-reply:
    a conversation continues its ONE run in place) with the reason injected first."""
    from datetime import UTC, datetime, timedelta

    from rsched.daemon.managers.schedule_once import OneShotManager

    server = tmp_server(tmp_path)
    conv_dir = tmp_path / "conversations" / "chatty"
    (conv_dir / "runs" / "20260722-090000").mkdir(parents=True)
    (conv_dir / "inbox").mkdir()
    (conv_dir / "routine.yaml").write_text(
        "slug: chatty\ndescription: test conversation\n", encoding="utf-8")
    server.conversations_home = tmp_path / "conversations"
    runner = FakeRunner()
    mgr = OneShotManager(server, runner)
    schedule_once.arm(server.routines_home, "conv--chatty",
                      fire_at=datetime.now(UTC) + timedelta(milliseconds=1),
                      reason="wake up", requested_by="chatty:20260722-090000")
    import asyncio
    await asyncio.sleep(0.01)
    await mgr.tick({})
    assert runner.resumed == [("chatty", "20260722-090000", "schedule_once")]
    assert runner.fired == []
    msgs = list((conv_dir / "inbox").glob("msg-once-*.json"))
    assert len(msgs) == 1 and "wake up" in msgs[0].read_text(encoding="utf-8")
    assert schedule_once.pending_requests(server.routines_home, "conv--chatty") == []
