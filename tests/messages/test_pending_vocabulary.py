"""A queued proposal's field values are judged at FILING, not on the operator's click (D229/F610)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from helpers import PRODUCES
from rsched.engine.actions.create_routine.handler import handle_create_routine
from rsched.engine.actions.manage_lane import handle_manage_lane
from rsched.messages import pending, pendingvocab
from servers import authed_client, seeded_server


@pytest.fixture
def server(tmp_path):
    return seeded_server(tmp_path)


@pytest.fixture
def sched_ctx(server, make_routine):
    """A ctx that looks like a SCHEDULED run: depth 0, dir under routines_home, so
    `runkind.is_root_conversation` is False — the caller whose proposals go to the queue."""
    d = make_routine(slug="routine-improver")
    return SimpleNamespace(server=server, depth=0,
                           routine=SimpleNamespace(slug="routine-improver", dir=d),
                           run_id="routine-improver:20261101-030000")


@pytest.fixture
def client(server):
    with authed_client(server) as c:
        yield c


def _create(ctx, action: dict) -> dict:
    return handle_create_routine(ctx, {"produces": PRODUCES, **action})


def _queued(server) -> list[dict]:
    return pending.load_all(server.routines_home)


def _unjudged_record(server, fields: dict, *, summary: str) -> str:
    """A record ON DISK that the judge never saw — a proposal filed before D229, or one written
    by hand. It cannot come from `pending.queue` any more (the judge sits there now, D229 part
    2), and the accept path must still read it exactly as it did: the operator's click is the
    LAST line of defence, not the only one."""
    from rsched.core.ids import now_iso
    from rsched.core.paths import atomic_write_json

    rec = {"id": pending.new_id(), "kind": "create_routine", "routine": "routine-improver",
           "run_id": "old-run", "created_at": now_iso(), "summary": summary, "fields": fields}
    d = pending.pending_dir(server.routines_home)
    d.mkdir(parents=True, exist_ok=True)
    atomic_write_json(d / f"{rec['id']}.json", rec)
    return str(rec["id"])


# ---- create_routine --------------------------------------------------------------------------

def test_a_slug_the_scaffold_would_refuse_is_refused_at_filing_with_the_field_named(
        server, sched_ctx):
    """`authoring.scaffold` raises "slug … is not kebab-case" — on the ACCEPT CLICK, because
    nothing judged the slug when the record was written."""
    obs = _create(sched_ctx, {"target": "FAU Comms Steward", "name": "FAU comms steward",
                              "prompt": "Watch the comms inbox.", "workflow": "general-task"})
    assert obs["rejected"] is True and not obs.get("queued")
    assert "slug:" in obs["reason"] and "kebab-case" in obs["reason"]
    assert _queued(server) == []        # the operator never sees a card he cannot accept


def test_the_conversation_only_generate_pseudo_pattern_is_refused_at_filing(server, sched_ctx):
    """`generate` is on the creation CATALOG (it drafts a new pattern while a user watches), so
    the handler's own catalog check passes it — and the Decisions page has no way to draft a
    pattern, so the accept hands `generate` to `scaffold` and gets "workflow 'generate' not
    found in the library". The one value that slipped through BOTH existing checks."""
    obs = _create(sched_ctx, {"target": "fau-comms-steward", "name": "FAU comms steward",
                              "prompt": "Watch the comms inbox.", "workflow": "generate"})
    assert obs["rejected"] is True and not obs.get("queued")
    assert "workflow:" in obs["reason"] and "generate" in obs["reason"]
    assert _queued(server) == []


def test_a_sound_creation_proposal_still_queues_and_still_materializes(server, sched_ctx,
                                                                       client):
    """The gate is at the FRONT: what was proposable stays proposable, and the accept path is
    untouched."""
    obs = _create(sched_ctx, {"target": "fau-comms-steward", "name": "FAU comms steward",
                              "prompt": "Watch the comms inbox.", "workflow": "general-task"})
    assert obs["queued"] is True and not obs.get("rejected")
    pid = client.get("/api/pending-creations").json()[0]["id"]
    assert client.post(f"/api/pending-creations/{pid}/materialize").status_code == 200
    assert (server.routines_home / "fau-comms-steward" / "routine.yaml").is_file()


# ---- manage_lane -----------------------------------------------------------------------------

def test_a_lane_member_naming_no_routine_is_refused_at_filing(server, sched_ctx):
    """The worst of the set, because the accept does NOT refuse it: `api_lanes` and
    `manage_lane` both demand that a member exist, but `creations.change_lane` passes
    members straight to the store — so the queue path alone built a lane naming a ghost."""
    obs = handle_manage_lane(sched_ctx, {"verb": "create", "name": "FAU comms",
                                         "members": ["routine-improver", "no-such-routine"]})
    assert obs["rejected"] is True and not obs.get("queued")
    assert "members:" in obs["reason"] and "no-such-routine" in obs["reason"]
    assert _queued(server) == []


def test_a_proposal_may_keep_the_stale_member_its_lane_already_holds(server, sched_ctx):
    """The accept takes it, and refusing it would leave a scheduled run no way to propose any
    edit of that lane's members."""
    from rsched.fleet import lanes

    lane = lanes.create(server.routines_home, name="G", members=[{"slug": "ghost"}])
    obs = handle_manage_lane(sched_ctx, {"verb": "update", "target": lane["id"],
                                         "members": ["ghost", "routine-improver"]})
    assert obs["queued"] is True and not obs.get("rejected")


def test_a_cron_croniter_cannot_parse_is_refused_at_filing(server, sched_ctx):
    obs = handle_manage_lane(sched_ctx, {"verb": "create", "name": "Nightly",
                                         "members": ["routine-improver"],
                                         "cron": "every night at 3"})
    assert obs["rejected"] is True and not obs.get("queued")
    assert "cron:" in obs["reason"] and "every night at 3" in obs["reason"]
    assert _queued(server) == []


def test_an_on_failure_outside_the_stores_own_vocabulary_is_refused_at_filing(server,
                                                                              sched_ctx):
    obs = handle_manage_lane(sched_ctx, {"verb": "create", "name": "FAU comms",
                                         "members": ["routine-improver"],
                                         "on_failure": "halt"})
    assert obs["rejected"] is True and not obs.get("queued")
    assert "on_failure:" in obs["reason"] and "halt" in obs["reason"]
    assert "stop" in obs["reason"] and "continue" in obs["reason"]
    assert _queued(server) == []


def test_a_lane_update_with_no_target_is_refused_at_filing_not_404d_on_the_click(server,
                                                                                 sched_ctx):
    obs = handle_manage_lane(sched_ctx, {"verb": "update", "members": ["routine-improver"]})
    assert obs["rejected"] is True and not obs.get("queued")
    assert "target:" in obs["reason"]
    assert _queued(server) == []


def test_a_sound_lane_proposal_still_queues_and_still_materializes(server, sched_ctx, client):
    from rsched.fleet import lanes

    obs = handle_manage_lane(sched_ctx, {"verb": "create", "name": "FAU comms",
                                         "members": ["routine-improver"], "cron": "0 3 * * *",
                                         "on_failure": "continue"})
    assert obs["queued"] is True and not obs.get("rejected")
    pid = client.get("/api/pending-creations").json()[0]["id"]
    assert client.post(f"/api/pending-creations/{pid}/materialize").status_code == 200
    [lane] = lanes.list_lanes(server.routines_home)
    assert lanes.member_slugs(lane) == ["routine-improver"] and lane["cron"] == "0 3 * * *"


# ---- the page's own half, and the records already on disk ------------------------------------

def test_the_decisions_page_shows_no_proposal_whose_accept_would_refuse_it(server, sched_ctx,
                                                                           client):
    """The operator's proof predicate, from his end: file every bad value this gate knows about
    and one good one, then read the page — one card, and it accepts."""
    _create(sched_ctx, {"target": "Not A Slug", "name": "N", "prompt": "p",
                        "workflow": "general-task"})
    _create(sched_ctx, {"target": "fau-comms-steward", "name": "F", "prompt": "p",
                        "workflow": "generate"})
    handle_manage_lane(sched_ctx, {"verb": "create", "name": "Ghost",
                                   "members": ["no-such-routine"]})
    handle_manage_lane(sched_ctx, {"verb": "create", "name": "Bad cron",
                                   "members": ["routine-improver"], "cron": "nightly"})
    _create(sched_ctx, {"target": "fau-comms-steward", "name": "FAU comms steward",
                        "prompt": "Watch the comms inbox.", "workflow": "general-task"})

    cards = client.get("/api/pending-creations").json()
    assert len(cards) == 1
    assert client.post(f"/api/pending-creations/{cards[0]['id']}/materialize").status_code == 200


def test_a_record_queued_before_this_change_still_materializes(server, sched_ctx, client):
    """An already-queued record must not become unacceptable. A record written straight to the
    queue is exactly what one filed before D229 looks like — the gate is at the filing seam, so
    the accept path reads it exactly as it did yesterday."""
    pid = _unjudged_record(
        server, {"slug": "legacy-one", "name": "Legacy one", "instruction": "do it",
                 "workflow": "general-task", "pattern": "", "setup": [], "done_when": [],
                 "finish_line": [], "never": [], "produces": PRODUCES},
        summary="routine 'legacy-one' from pattern 'general-task'")
    assert client.post(f"/api/pending-creations/{pid}/materialize").status_code == 200
    assert (server.routines_home / "legacy-one" / "routine.yaml").is_file()


def test_the_judge_reads_the_live_vocabulary_not_a_copy_of_it(server, make_routine):
    """A second hardcoded list would be the defect in a new place. The member check answers to
    the REGISTRY: a slug it refuses today passes the moment that routine exists."""
    bad = {"verb": "create", "name": "L", "members": ["later-routine"]}
    assert "later-routine" in pendingvocab.problem(server, "manage_lane", bad)
    make_routine(slug="later-routine")
    assert pendingvocab.problem(server, "manage_lane", bad) == ""


def test_the_refusal_reaches_the_model_as_prose_naming_the_field(server, sched_ctx):
    """The refusal is only useful if the FILING RUN reads it. F328's own lesson was that
    teaching the handlers and not the renderers makes an observation lie, so the rendered line
    — the model's whole view of this turn — is asserted, not just the dict."""
    from rsched.engine.observations.routines import create_routine, manage_lane

    obs = handle_manage_lane(sched_ctx, {"verb": "create", "name": "Nightly",
                                         "members": ["routine-improver"], "cron": "nightly"})
    line = manage_lane(obs)
    assert line.startswith("OBSERVATION (manage_lane REJECTED)")
    assert "cron:" in line and "nightly" in line
    # and it must not read as a filed proposal: `queued` is False, so the shared queued
    # branch (routines.QUEUEABLE_KINDS) must not claim an id that does not exist
    assert "QUEUED as proposal" not in line

    bad_slug = _create(sched_ctx, {"target": "Not A Slug", "name": "N", "prompt": "p",
                                   "workflow": "general-task"})
    routine_line = create_routine(bad_slug)
    assert routine_line.startswith("OBSERVATION (create_routine REJECTED)")
    assert "slug:" in routine_line


# ---- the judge sits in the WRITER, not in the two observation builders -----------------------

#: The re-file tail every refusal ends with, copied here VERBATIM as it stood before the judge
#: moved into the writer. Together with the head below it is the byte pin the move answers to:
#: the two filing paths' refusals must read exactly as they did (D229 part 2).
REFILE_TAIL = ("Nothing was queued. Correct the field and file it again this run, or — if it "
               "needs a decision only the operator can make — say so in your finish summary. A "
               "proposal carrying this value would reach his Decisions page as a card he can "
               "read and not take: the accept would refuse it and nothing would be created.")


def test_a_writer_that_goes_straight_to_the_queue_is_judged_too(server):
    """D229 part 2. The judge used to sit in the two filing OBSERVATIONS, so it guarded the two
    paths that existed rather than the queue itself: a third filing path added later would write
    an unjudged record and hand the refusal back to the operator's click. It now sits at the
    write, where every writer must pass — `queue` refuses instead of filing."""
    fields = {"slug": "fau-comms-steward", "name": "F", "instruction": "p",
              "workflow": "generate", "pattern": "", "produces": PRODUCES}
    with pytest.raises(pending.Refused, match="workflow:"):
        pending.queue(server, kind="create_routine", routine="routine-improver",
                      run_id="r:1", fields=fields, summary="s")
    assert _queued(server) == []


def test_the_two_filing_paths_refusals_are_byte_identical_after_the_move(server, sched_ctx):
    """A refactor, not a behaviour change: the refusal the filing run reads is the same string,
    head and tail, and the observation keeps the same keys."""
    obs = _create(sched_ctx, {"target": "fau-comms-steward", "name": "FAU comms steward",
                              "prompt": "Watch the comms inbox.", "workflow": "generate"})
    assert obs["reason"].startswith(
        "create_routine proposal refused at filing — workflow: 'generate' is not a pattern the "
        "library holds. `generate` is the conversation flow's own choice — it DRAFTS a new "
        "pattern while a user watches, and the Decisions page has no way to draft one, so it is "
        "never a queued proposal's workflow. Pick one the library has: ")
    assert obs["reason"].endswith(REFILE_TAIL)
    assert set(obs) == {"kind", "rejected", "queued", "reason", "slug"}

    lane = handle_manage_lane(sched_ctx, {"verb": "create", "name": "Nightly",
                                          "members": ["routine-improver"], "cron": "nightly"})
    assert lane["reason"].startswith("manage_lane proposal refused at filing — cron: ")
    assert lane["reason"].endswith(REFILE_TAIL)
    assert set(lane) == {"kind", "rejected", "queued", "reason", "verb"}


# ---- the settings pattern: LOUD at the accept first, then judged at filing ------------------

def test_an_unknown_settings_pattern_is_refused_at_the_accept_instead_of_silently_dropped(
        server, client):
    """D229 part 1. `scaffold` read the pattern with `patterns.read(...) or {}`: an unknown slug
    answered None, `settings` fell to {}, the `pattern:` key was left OUT of routine.yaml and
    `recommend.at_creation` was handed "" — so the operator's click built a routine following
    NOTHING and said so nowhere. That silence is why filing could not judge `pattern` (a filing
    check stricter than the accept would refuse a proposal that works), so the loudness lands
    at the accept FIRST."""
    pid = _unjudged_record(
        server, {"slug": "patterned-one", "name": "Patterned one", "instruction": "do it",
                 "workflow": "general-task", "pattern": "no-such-pattern", "setup": [],
                 "done_when": [], "finish_line": [], "never": [], "produces": PRODUCES},
        summary="routine 'patterned-one'")
    answer = client.post(f"/api/pending-creations/{pid}/materialize")
    assert answer.status_code == 400
    assert "pattern" in answer.json()["detail"] and "no-such-pattern" in answer.json()["detail"]
    assert not (server.routines_home / "patterned-one").exists()
    assert len(client.get("/api/pending-creations").json()) == 1   # still his to fix or discard


def test_the_scaffold_names_the_pattern_field_rather_than_building_a_routine_without_one(server):
    """The raise is `scaffold`'s, where the drop was: every caller already turns a ValueError
    from it into a legible refusal (the CLI's `error:`, the conversation's error observation,
    the accept's 400), so one check serves all three."""
    from rsched.authoring.scaffold import scaffold

    with pytest.raises(ValueError, match="pattern"):
        scaffold(server, slug="patterned-one", name="Patterned one", instruction="do it",
                 workflow_slug="general-task", pattern="no-such-pattern")
    assert not (server.routines_home / "patterned-one").exists()


def test_a_pattern_the_accept_now_refuses_is_refused_at_filing_too(server, sched_ctx):
    """Only once the accept is loud may filing judge `pattern` — and then it must judge exactly
    the same condition, never a stricter one: non-empty and not in the live store."""
    obs = _create(sched_ctx, {"target": "fau-comms-steward", "name": "FAU comms steward",
                              "prompt": "Watch the comms inbox.", "workflow": "general-task",
                              "pattern": "no-such-pattern"})
    assert obs["rejected"] is True and not obs.get("queued")
    assert "pattern:" in obs["reason"] and "no-such-pattern" in obs["reason"]
    assert _queued(server) == []


def test_a_queue_kind_with_no_fixed_vocabulary_is_left_alone(server):
    """The gate covers the two kinds that carry vocabulary. `library-drift` and the rest carry
    report ids and prose — judging them here would refuse proposals that work."""
    assert pendingvocab.problem(server, "library-drift", {"entity": "rule:anything"}) == ""
