"""An armed one-shot as a record: how its instant is read, the spool that holds it until it fires
or is cancelled, and the `schedule_run` action a run arms one with.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from helpers import tmp_server
from once_builders import once_routine
from rsched.engine.actions.outbound import handle_schedule_run
from rsched.engine.actions.validate import validate_action
from rsched.hooks import store as hookstore
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.scheduling import schedule_once


def _loop(server, *, run_id="run:1", slug="runner-r", dir_=None):
    """The part of a live loop the action's handler reads."""
    ctx = SimpleNamespace(server=SimpleNamespace(routines_home=server.routines_home),
                          routine=SimpleNamespace(slug=slug,
                                                  dir=dir_ or server.routines_home / slug),
                          run_id=run_id)
    return SimpleNamespace(ctx=ctx)


# ---- the instant ----------------------------------------------------------------------------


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
    """What a datetime cannot hold raises OverflowError of its own, which neither the route nor the
    engine catches: one typo would end the run."""
    with pytest.raises(ValueError, match="out of range"):
        schedule_once.parse_fire_at(spec, datetime(2026, 1, 1, tzinfo=UTC))


def test_handle_schedule_run_reports_an_out_of_range_fire_at(tmp_path):
    server = tmp_server(tmp_path)
    once_routine(server, "tgt")
    obs = handle_schedule_run(_loop(server), {"target": "tgt", "fire_at": "+99999999999d"})
    assert "out of range" in obs["bad_fire_at"]
    assert schedule_once.pending_requests(server.routines_home, "tgt") == []


# ---- the spool ------------------------------------------------------------------------------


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


# ---- the action -----------------------------------------------------------------------------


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


def test_handle_schedule_run_arms_then_cancels(tmp_path):
    server = tmp_server(tmp_path)
    once_routine(server, slug="target-r")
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
    """An unknown target comes back with the slugs there are, and a near miss with the likely one,
    so the run does not guess."""
    server = tmp_server(tmp_path)
    once_routine(server, slug="target-r")
    loop = _loop(server)
    ghost = handle_schedule_run(loop, {"target": "ghost", "fire_at": "+3d",
                                       "reason": "g"})
    assert ghost["unknown_target"]
    assert "target-r" in ghost["valid_targets"]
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
    once_routine(server, "target-r")
    loop = _loop(server)
    armed = {handle_schedule_run(loop, {"target": "target-r", "fire_at": when, "reason": "x"})[
        "armed"] for when in ("+1d", "+2d")}

    obs = handle_schedule_run(loop, {"target": "target-r", "cancel": True})

    assert obs["cancelled"] == 2
    ended = {h.id for h in hookstore.read_hooks(server.routines_home)
             if (h.trigger or {}).get("event") == "cancelled"}
    assert ended == armed


def test_handle_schedule_run_conversation_self_target(tmp_path):
    """A conversation may always arm itself. Its spool entry carries a prefix of its own, so a
    routine of the same name is never fired for it."""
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
