"""A proposal carrying a value the accept would refuse never reaches the user: it is refused where it
is filed, to the run that can still correct it, against the vocabulary as it is now."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from helpers import PRODUCES
from rsched.authoring.scaffold import scaffold
from rsched.core.paths import atomic_write_json
from rsched.engine.actions.create_routine.handler import handle_create_routine
from rsched.engine.actions.manage_lane import handle_manage_lane
from rsched.engine.observations.render import format_observation
from rsched.fleet import lanes
from rsched.messages import pending, pendingvocab
from servers import authed_client, seeded_server

SENDER = "routine-improver"
ROUTINE = {"target": "comms-steward", "name": "Comms steward", "prompt": "Watch the inbox.",
           "workflow": "general-task", "produces": PRODUCES}
LANE = {"verb": "create", "name": "Comms", "members": [SENDER]}


@pytest.fixture
def server(tmp_path):
    return seeded_server(tmp_path)


@pytest.fixture
def ctx(server, make_routine):
    """A scheduled run: with no user watching, what it creates is queued for one."""
    d = make_routine(slug=SENDER)
    return SimpleNamespace(server=server, depth=0, routine=SimpleNamespace(slug=SENDER, dir=d),
                           run_id=f"{SENDER}:20261101-030000")


def _accept(server, proposal_id: str):
    """The user's click on the one card the page shows."""
    with authed_client(server) as client:
        assert [card["id"] for card in client.get("/api/pending-creations").json()] == [
            proposal_id]
        return client.post(f"/api/pending-creations/{proposal_id}/materialize")


@pytest.mark.parametrize(("propose", "action", "says"), [
    (handle_create_routine, {**ROUTINE, "target": "Comms Steward"}, ("slug:", "kebab-case")),
    # it drafts a new pattern while a user watches, which the page has no way to do
    (handle_create_routine, {**ROUTINE, "workflow": "generate"},
     ("workflow:", "generate", "DRAFTS a new pattern", "Pick one the library has: ")),
    (handle_create_routine, {**ROUTINE, "pattern": "no-such"}, ("pattern:", "no-such")),
    # the accept takes this one, and builds a lane naming a ghost
    (handle_manage_lane, {**LANE, "members": [SENDER, "no-such"]}, ("members:", "no-such")),
    (handle_manage_lane, {**LANE, "cron": "every night at 3"}, ("cron:", "every night at 3")),
    (handle_manage_lane, {**LANE, "on_failure": "halt"},
     ("on_failure:", "halt", "stop", "continue")),
    (handle_manage_lane, {"verb": "update", "members": [SENDER]}, ("target:",)),
])
def test_a_value_the_accept_would_refuse_is_refused_at_filing(server, ctx, propose, action, says):
    """The user would see a card he can read and not take. The run reads which field it was and
    what it may do now, and nothing that sounds like a proposal filed."""
    obs = propose(ctx, action)
    assert obs["rejected"] is True and not obs.get("queued")
    assert pending.load_all(server.routines_home) == []
    told = format_observation(obs)
    assert told.startswith(f"OBSERVATION ({obs['kind']} REJECTED)")
    assert f"proposal refused at filing — {says[0]}" in told
    assert all(said in told for said in says)
    assert "Nothing was queued. Correct the field and file it again this run" in told
    assert "QUEUED as proposal" not in told


def test_a_sound_routine_is_queued_and_the_click_builds_it(server, ctx):
    """Beside a refused one, it is the only card there is."""
    handle_create_routine(ctx, {**ROUTINE, "workflow": "generate"})
    obs = handle_create_routine(ctx, dict(ROUTINE))
    assert obs["queued"] is True and not obs.get("rejected")
    (record,) = pending.load_all(server.routines_home)
    assert _accept(server, record["id"]).status_code == 200
    assert (server.routines_home / "comms-steward" / "routine.yaml").is_file()


def test_a_sound_lane_is_queued_and_the_click_builds_it(server, ctx):
    obs = handle_manage_lane(ctx, {**LANE, "cron": "0 3 * * *", "on_failure": "continue"})
    assert obs["queued"] is True and not obs.get("rejected")
    (record,) = pending.load_all(server.routines_home)
    assert _accept(server, record["id"]).status_code == 200
    (lane,) = lanes.list_lanes(server.routines_home)
    assert (lanes.member_slugs(lane), lane["cron"], lane["on_failure"]) == (
        [SENDER], "0 3 * * *", "continue")


def test_a_lane_may_keep_the_ghost_it_already_holds(server, ctx):
    """Refused, no scheduled run could propose any change to that lane's members."""
    lane = lanes.create(server.routines_home, name="G", members=[{"slug": "ghost"}])
    obs = handle_manage_lane(ctx, {"verb": "update", "target": lane["id"],
                                   "members": ["ghost", SENDER]})
    assert obs["queued"] is True and not obs.get("rejected")


def test_the_vocabulary_is_the_live_one(server, make_routine):
    """A slug refused today passes once that routine exists: a second list would go stale."""
    fields = {**LANE, "members": ["later-routine"]}
    assert "later-routine" in pendingvocab.problem(server, "manage_lane", fields)
    make_routine(slug="later-routine")
    assert pendingvocab.problem(server, "manage_lane", fields) == ""


def test_a_kind_that_carries_only_prose_is_not_judged(server):
    assert pendingvocab.problem(server, "library-drift", {"entity": "rule:anything"}) == ""


def test_the_queue_itself_refuses_whoever_writes_to_it(server):
    """Judged in the two handlers, a third way to file would hand the refusal back to the user's
    click."""
    with pytest.raises(pending.Refused, match="workflow:"):
        pending.queue(server, kind="create_routine", routine=SENDER, run_id="r:1", summary="s",
                      fields={"slug": "comms-steward", "name": "C", "instruction": "p",
                              "workflow": "generate", "pattern": "", "produces": PRODUCES})
    assert pending.load_all(server.routines_home) == []


def test_the_click_refuses_a_record_nobody_judged_and_keeps_its_card(server):
    """One written by hand reaches the accept as it is. Building the routine without the pattern it
    names would leave it following nothing, and nobody told."""
    fields = {"slug": "comms-steward", "name": "C", "instruction": "do it",
              "workflow": "general-task", "pattern": "no-such", "setup": [], "done_when": [],
              "finish_line": [], "never": [], "produces": PRODUCES}
    proposal_id = pending.new_id()
    atomic_write_json(pending.pending_dir(server.routines_home) / f"{proposal_id}.json", {
        "id": proposal_id, "kind": "create_routine", "routine": SENDER, "run_id": "old-run",
        "created_at": "2026-10-21T01:35:05+02:00", "summary": "s", "fields": fields})
    answer = _accept(server, proposal_id)
    assert answer.status_code == 400
    assert "pattern" in answer.json()["detail"] and "no-such" in answer.json()["detail"]
    assert not (server.routines_home / "comms-steward").exists()
    assert [r["id"] for r in pending.load_all(server.routines_home)] == [proposal_id]


def test_the_scaffold_refuses_an_unknown_pattern_for_every_caller(server):
    """The command line and a conversation build through it too."""
    with pytest.raises(ValueError, match="pattern"):
        scaffold(server, slug="patterned", name="Patterned", instruction="do it",
                 workflow_slug="general-task", pattern="no-such")
    assert not (server.routines_home / "patterned").exists()
