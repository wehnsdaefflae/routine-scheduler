"""A `config_patch` on an ask: it rides the record to the page that applies it, and every shape the
apply would answer with an error, or would apply against the user's own pick, is refused on the
turn that asked."""

from __future__ import annotations

from ask_loops import ask_loop, pending_records
from helpers import run_context, server_for, transcript_events
from rsched.core.paths import read_json
from rsched.engine.asks import batch
from rsched.engine.asks.protocol import handle_ask
from rsched.engine.loop.runtime import run_routine
from rsched.settings import config_bridge
from scripted_endpoint import finish

TS = "20261202-150000"
PATCH = {"budgets": {"max_turns": 90}}


def test_deferred_ask_carries_config_patch_for_the_bridge(make_routine, scripted):
    """The config bridge: a revise run routes a config-shaped request to a deferred ask_user
    carrying a config_patch (a run can't edit routine.yaml itself); it rides the durable
    decision record for the Decisions page's one-click apply."""
    d = make_routine(slug="cbridge")
    patch = {"budgets": {"max_turns": 120}}
    scripted([
        {"say": "propose the config change", "kind": "ask_user", "mode": "deferred",
         "question": "Raise the turn budget to 120?", "config_patch": patch},
        finish(),
    ])
    status, _ = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    recs = [read_json(p) for p in (d / "questions" / "pending").glob("*.json")]
    assert len(recs) == 1 and recs[0]["config_patch"] == patch
    # a patch for the asker itself carries no target: absence IS "apply to me"
    assert "config_target" not in recs[0]


def test_config_patch_names_another_routine_as_its_target(make_routine, scripted):
    """A patch may be for another routine; its name leaves the body, so what the endpoint is sent
    is config alone."""
    d = make_routine(slug="optimizer")
    make_routine(slug="suedlink-wlf")          # the target must actually exist
    scripted([
        {"say": "propose it for suedlink-wlf", "kind": "ask_user", "mode": "deferred",
         "question": "Raise suedlink-wlf to 120 turns?",
         "config_patch": {"routine": "suedlink-wlf", "budgets": {"max_turns": 120}}},
        finish(),
    ])
    status, _ = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    recs = [read_json(p) for p in (d / "questions" / "pending").glob("*.json")]
    assert len(recs) == 1
    assert recs[0]["config_target"] == "suedlink-wlf"
    # `routine` was consumed as the target — the body left for PATCH is the config alone,
    # which the endpoint's extra="forbid" would otherwise 422 on.
    assert recs[0]["config_patch"] == {"budgets": {"max_turns": 120}}


def test_config_patch_target_that_names_no_routine_is_refused(make_routine, scripted):
    """An unresolvable target is refused on the turn that asked, never redirected to the asker, and
    files no record, so no apply button can promise a patch that would land on the wrong routine
    (F458)."""
    d = make_routine(slug="optimizer2")
    scripted([
        {"say": "propose it for a routine that does not exist", "kind": "ask_user",
         "mode": "deferred", "question": "Raise it?",
         "config_patch": {"routine": "no-such-routine", "budgets": {"max_turns": 120}}},
        finish(),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    assert not list((d / "questions" / "pending").glob("*.json"))
    obs = next(e for e in transcript_events(run_dir)
               if e["type"] == "observation" and e["payload"].get("error"))
    assert "no-such-routine" in obs["payload"]["error"]


def test_a_routine_proposal_naming_a_conversation_field_is_refused_at_filing(
        make_routine, scripted):
    """End to end through `ask_user`: no record is filed, so no button promises a field the
    routine endpoint answers with 422."""
    d = make_routine(slug="titler")
    scripted([
        {"say": "rename myself", "kind": "ask_user", "mode": "deferred",
         "question": "Rename?", "config_patch": {"title": "Nicer name"}},
        finish(),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    assert not list((d / "questions" / "pending").glob("*.json"))
    obs = next(e for e in transcript_events(run_dir)
               if e["type"] == "observation" and e["payload"].get("error"))
    assert "'title'" in obs["payload"]["error"]
    assert "routine config" in obs["payload"]["error"]


def test_a_config_patch_the_apply_would_refuse_is_refused_at_filing():
    """A key no routine PATCH takes is refused with the keys that would work, where a filed record
    would show the user a button that answers 422."""
    from rsched.settings.config_bridge import patch_shape

    bad = patch_shape({"filesystem": {"read": ["/srv/project"]}})
    assert "filesystem" in bad
    assert "fs_read_roots" in bad and "fs_write_roots" in bad   # it teaches the right keys

    # the routing keys are not fields, and a real patch passes untouched
    assert patch_shape({"routine": "suedlink-wlf", "budgets": {"max_turns": 120}}) == ""
    assert patch_shape({"fs_read_roots": ["/srv/x"]}) == ""
    assert patch_shape({}) == ""
    assert patch_shape(None) == ""
    # a key no routine PATCH takes is named as such
    assert "routine config" in patch_shape({"config": {}})


def test_the_config_patch_gate_speaks_the_surface_it_applies_to():
    """A routine's proposal is applied by `PATCH /api/routines/…`, a conversation's own by
    `PATCH /api/conversations/…`: two models, two vocabularies. Judged against their union,
    `title` passed on a routine proposal and `schedule` on a conversation's — each a 422 on the
    operator's click, the dead button this gate exists to prevent."""
    from rsched.settings.config_bridge import patch_shape
    from rsched.settings.patchmodels import ConversationPatch, RoutinePatch

    for field in RoutinePatch.model_fields:
        assert patch_shape({field: "whatever"}) == "", f"{field} is routine config"
    for field in ConversationPatch.model_fields:
        assert patch_shape({field: "x"}, conversation=True) == "", f"{field} (conv)"
    for field in ("title", "workdir", "workflow"):
        assert "routine config" in patch_shape({field: "x"}), field
    for field in ("schedule", "permissions", "rules", "enabled"):
        assert "conversation config" in patch_shape({field: "x"}, conversation=True)
    # a resolved ROUTINE target is proposing that routine's config, whoever asked
    assert patch_shape({"schedule": {}}, "suedlink-wlf", conversation=True) == ""


def test_a_decision_filed_into_a_conversation_is_judged_as_conversation_config(tmp_path):
    """Where the record LANDS decides the surface: the Decisions page applies an untargeted
    patch from a conversation's pending dir through `PATCH /api/conversations/…`. A child files
    into its ROOT's dir, so a child of a conversation is judged as the conversation."""
    from types import SimpleNamespace

    from rsched.runs.runkind import lands_in_conversation

    convs, routines = tmp_path / "conversations", tmp_path / "routines"
    (convs / "c1").mkdir(parents=True)
    (routines / "r1").mkdir(parents=True)
    server = SimpleNamespace(conversations_home=convs)
    assert lands_in_conversation(SimpleNamespace(root_routine_dir=convs / "c1", server=server))
    assert not lands_in_conversation(
        SimpleNamespace(root_routine_dir=routines / "r1", server=server))


def _asker(tmp_path, home: str, slug: str, *extra_routines: str):
    """A minimal ctx for the target resolver: the asker's dir under `home` (routines or
    conversations), both homes real, and `extra_routines` installed as routines."""
    from types import SimpleNamespace

    homes = {h: tmp_path / h for h in ("routines", "conversations")}
    for name in extra_routines:
        (homes["routines"] / name).mkdir(parents=True, exist_ok=True)
        (homes["routines"] / name / "routine.yaml").write_text("name: x\n", encoding="utf-8")
    d = homes[home] / slug
    d.mkdir(parents=True, exist_ok=True)
    server = SimpleNamespace(routines_home=homes["routines"],
                             conversations_home=homes["conversations"])
    return SimpleNamespace(routine=SimpleNamespace(dir=d, slug=slug), root_routine_dir=d,
                           server=server)


def test_a_conversation_names_a_routine_by_the_routines_home(tmp_path):
    """Resolved under the asker's own home, a conversation's proposal for a routine was refused
    — or, when the slug matched another conversation, it reached the Decisions page, which
    posted it to /api/routines/<the asking conversation>: a 404."""
    from rsched.settings.config_bridge import patch_target

    ctx = _asker(tmp_path, "conversations", "c1", "target")
    _asker(tmp_path, "conversations", "c2")          # a conversation is not a routine target
    assert patch_target(ctx, {"routine": "target"}, conversation=True) == ("target", "")
    err = patch_target(ctx, {"routine": "c2"}, conversation=True)[1]
    assert "no such routine" in err
    assert str(tmp_path / "routines") in err


def test_naming_yourself_is_yourself_only_for_a_routine(tmp_path):
    """A routine naming its own slug proposes for itself; a conversation that happens to share
    that slug is proposing for the ROUTINE of that name. A child run files into its root's
    dir, so its root decides — and its targets resolve like any other asker's."""
    from types import SimpleNamespace

    from rsched.settings.config_bridge import patch_target

    routine = _asker(tmp_path, "routines", "shared", "shared", "target")
    assert patch_target(routine, {"routine": "shared"}) == ("", "")
    conv = _asker(tmp_path, "conversations", "shared")
    assert patch_target(conv, {"routine": "shared"}, conversation=True) == ("shared", "")
    routine.routine = SimpleNamespace(dir=routine.root_routine_dir / "runs" / "t" / "sub" / "1",
                                      slug="shared-1")
    assert patch_target(routine, {"routine": "target"}) == ("target", "")


def _ask(**fields) -> dict:
    return {"kind": "ask_user", "say": "asking", **fields}


def test_the_predicate_is_the_combination_and_nothing_else():
    """One patch beside several options is the dishonest shape. A patch with no options is the
    ordinary apply card; options with no patch are an ordinary choice; one option beside a patch
    is the shape the operator asked for."""
    assert config_bridge.patch_options(PATCH, ["a", "b"])
    assert config_bridge.patch_options(PATCH, ["a", "b", "c"])
    assert not config_bridge.patch_options(PATCH, [])
    assert not config_bridge.patch_options(PATCH, None)
    assert not config_bridge.patch_options(PATCH, ["raise it to 90"])
    assert not config_bridge.patch_options(None, ["a", "b"])
    assert not config_bridge.patch_options({}, ["a", "b"])


def test_the_refusal_teaches_both_shapes_that_are_allowed():
    """A refusal that does not say what to do instead costs the run another turn to find out,
    and this one has two correct answers depending on what the run actually wanted."""
    error = config_bridge.patch_options(PATCH, ["raise it", "leave it", "something else"])
    assert "at most ONE option" in error
    assert "offers 3" in error
    assert "restates this patch's own payload" in error
    assert "drop the `config_patch`" in error


def test_a_patch_beside_several_options_files_no_record_at_all(make_routine):
    """Refused at the seam that WRITES the record, so it reaches no surface of his — the point
    of refusing at ask time rather than at apply time."""
    d = make_routine(slug="twoopt")
    obs = handle_ask(ask_loop(run_context(d, TS, turn=3)),
                     _ask(question="Which model?", options=["keep GLM", "switch to Kimi"],
                          config_patch={"models": {"uncensored": "Kimi"}}),
                     poll_s=0.01)
    assert obs["kind"] == "ask_user"
    assert "at most ONE option" in obs["error"]
    assert pending_records(d) == [], "a refused ask must file nothing"


def test_one_option_beside_a_patch_is_filed_with_its_patch(make_routine):
    """The shape the operator asked for: one option whose text restates the payload."""
    d = make_routine(slug="oneopt")
    handle_ask(ask_loop(run_context(d, TS, turn=3)),
               _ask(question="Raise the turn budget to 90?", options=["raise it to 90"],
                    config_patch=PATCH), poll_s=0.01)
    [record] = pending_records(d)
    assert record["options"] == ["raise it to 90"]
    assert record["config_patch"] == PATCH


def test_an_apply_card_with_no_options_is_untouched(make_routine):
    """The common case — the whole card IS the proposal — and it must keep working."""
    d = make_routine(slug="noopt")
    handle_ask(ask_loop(run_context(d, TS, turn=3)), _ask(question="Raise the turn budget to 90?",
                                    config_patch=PATCH), poll_s=0.01)
    [record] = pending_records(d)
    assert record["config_patch"] == PATCH
    assert record["options"] == []


def test_a_multi_option_question_without_a_patch_is_untouched(make_routine):
    """Nothing about offering choices is wrong; it is offering ONE executable payload beside
    several of them that is."""
    d = make_routine(slug="plainopt")
    handle_ask(ask_loop(run_context(d, TS, turn=3)), _ask(question="Which day?", options=["Mon", "Tue", "Wed"]),
               poll_s=0.01)
    [record] = pending_records(d)
    assert record["options"] == ["Mon", "Tue", "Wed"]
    assert "config_patch" not in record


def test_a_batch_entry_is_refused_on_its_own_and_the_others_still_file(make_routine):
    """A batch files each question through the same seam, so the guard covers it — and a
    refusal must not cost the sibling questions their cards."""
    d = make_routine(slug="batchopt")
    obs = batch.handle(ask_loop(run_context(d, TS, turn=3)), _ask(questions=[
        {"question": "Which model?", "options": ["keep", "switch"], "config_patch": PATCH},
        {"question": "Which day?", "options": ["Mon", "Tue"]}]), poll_s=0.01)

    assert obs["count"] == 1, "only the honest question reached his page"
    assert len(obs["refused"]) == 1
    assert "at most ONE option" in obs["refused"][0]["error"]
    questions = [r["question"] for r in pending_records(d)]
    assert questions == ["Which day?"]
