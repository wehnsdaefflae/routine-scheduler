"""A fire owes one label: it lands on that reminder's own tally, it answers one hold once, one
action may carry several, and a fire left unlabelled is asked about once."""

from __future__ import annotations

from helpers import prompt_text, reminder, seed_local_reminders, set_capabilities
from reminder_builders import finish_run, observed, run_with_reminders
from rsched.core.schema_guard import validate
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.fieldshapes import canonical
from rsched.engine.actions.validate import normalize_action, validate_action
from rsched.permissions.grantpolicy import load_policy
from rsched.reminders import store
from scripted_endpoint import finish, util, write_file


def _problems(tmp_path, feedback):
    on = load_policy(tmp_path, [], {"reminders": "local"})
    return validate_action({"say": "s", "kind": "read_file", "path": "a.md",
                            "remind_feedback": feedback}, grants=on)


def test_the_label_lands_on_the_held_reminders_tally(make_routine, scripted):
    replies = [util("danger", args=["--wipe"]),
               {**write_file("state/other.txt", content="x"),
                "remind_feedback": {"id": "rem-d", "label": "would_have"}},
               finish()]
    d, ep, events = run_with_reminders(
        make_routine, scripted, replies,
        local=[reminder(rid="rem-d", regex="^util:danger", desc="it wipes the workdir")])

    kinds = [o["kind"] for o in observed(events)]
    assert kinds == ["reminder_hold", "write_file"]      # the util never reached the executor
    tally = store.load_local(d)[0][0].stats
    assert tally["fires"] == 1 and tally["would_have"] == 1
    assert "rem-d labelled would_have" in prompt_text(ep)


def test_an_unlabelled_fire_is_asked_about_once(make_routine, scripted):
    """The label is asked for and never required: rejecting an action for omitting
    bookkeeping would put the layer in the way of the work."""
    replies = [util("danger"), write_file("state/a.txt"), write_file("state/b.txt"),
               write_file("state/c.txt"), finish()]
    _d, ep, _events = run_with_reminders(
        make_routine, scripted, replies,
        local=[reminder(rid="rem-d", regex="^util:danger", desc="it wipes the workdir")])
    shown = prompt_text(ep)
    assert shown.count("STILL unlabelled") == 1


def test_a_label_with_no_hold_behind_it_is_not_recorded(make_routine, scripted):
    """A label answers one hold, once; counting a second would inflate the tally the pattern
    is judged by."""
    replies = [util("danger"),                                              # held: one label owed
               {**write_file("state/a.txt"),
                "remind_feedback": {"id": "rem-h", "label": "would_have"}},  # recorded
               {**write_file("state/b.txt"),
                "remind_feedback": {"id": "rem-h", "label": "would_have"}},  # nothing owed any more
               finish()]
    d, ep, _events = run_with_reminders(
        make_routine, scripted, replies,
        local=[reminder(rid="rem-h", regex="^util:danger", desc="it wipes the workdir")])
    tally = store.load_local(d)[0][0].stats
    assert (tally["fires"], tally["would_have"]) == (1, 1)
    assert "a label answers one hold, once" in prompt_text(ep)


def test_a_deferred_finish_does_not_re_record_its_label(make_routine, scripted):
    """A finish handed back for revision comes again with its side fields intact, so the
    label is charged once and not once per attempt."""
    labelled = {**finish(), "remind_feedback": {"id": "rem-r", "label": "didnt"}}
    # the hold executes nothing, so the first finish is set aside with its label already applied
    replies = [util("danger"), labelled, write_file("state/went-ahead.txt"), labelled]
    d, _ep, events = run_with_reminders(
        make_routine, scripted, replies,
        local=[reminder(rid="rem-r", regex="^util:danger", desc="it wipes the workdir")])
    rejected = [o for o in observed(events) if o.get("rejected")]
    assert rejected, "the first finish must have been set aside for this to test anything"
    tally = store.load_local(d)[0][0].stats
    assert tally["fires"] == 1
    assert tally["didnt"] == 1


def test_the_side_fields_ride_a_finish(make_routine, scripted):
    """The last turn is where a `did` or `didnt` is known, so a finish carries its label and
    its op."""
    replies = [util("danger"),
               write_file("state/went-ahead.txt"),
               {**finish(), "remind_feedback": {"id": "rem-f", "label": "didnt"},
                "remind": {"op": "revise", "id": "rem-f", "description": "sharper"}}]
    d, _ep, _events = run_with_reminders(
        make_routine, scripted, replies,
        local=[reminder(rid="rem-f", regex="^util:danger", desc="vague")])
    saved = store.load_local(d)[0]
    assert saved[0].description == "sharper"
    assert saved[0].stats == {"fires": 1, "could_not": 0, "would_have": 0, "did": 0,
                              "didnt": 1}


def test_a_list_of_labels_is_accepted(tmp_path):
    """One action can meet several cautions, so it carries several labels; both the schema
    and the semantic layer accept the list."""
    action = {"say": "s", "kind": "read_file", "path": "a.md",
              "remind_feedback": [{"id": "rem-1", "label": "would_have"},
                                  {"id": "rem-2", "label": "could_not"}]}
    assert not validate(action, ACTION_SCHEMA)
    assert not _problems(tmp_path, action["remind_feedback"])


def test_one_label_is_accepted_as_an_object(tmp_path):
    assert not _problems(tmp_path, {"id": "rem-1", "label": "would_have"})


def test_an_entry_in_a_list_is_judged_like_a_lone_one(tmp_path):
    """A list must not become a hole where a bad label passes."""
    bad = _problems(tmp_path, [{"id": "rem-1", "label": "would_have"},
                               {"id": "rem-2", "label": "nope"}])
    assert bad and "must be one of" in bad[0]
    missing = _problems(tmp_path, [{"label": "did"}])
    assert missing and "must name the reminder" in missing[0]


def test_the_same_reminder_twice_is_refused(tmp_path):
    """A second entry for one id is evidence about nothing."""
    dup = _problems(tmp_path, [{"id": "rem-1", "label": "did"},
                               {"id": "rem-1", "label": "didnt"}])
    assert dup and "same reminder twice" in dup[0]


def test_the_refusal_of_a_non_object_teaches_the_list_form(tmp_path):
    """A run that wrote neither shape is told both."""
    bad = _problems(tmp_path, "rem-1 would_have")
    assert bad and "must be an object" in bad[0] and "LIST" in bad[0]


def test_shorthand_is_repaired_per_entry():
    """`{<id>: <label>}` is repaired inside a list as it is alone."""
    out = canonical({"kind": "read_file", "remind_feedback": [
        {"rem-1": "would_have"}, {"id": "rem-2", "label": "did"}]})
    assert out["remind_feedback"] == [{"id": "rem-1", "label": "would_have"},
                                      {"id": "rem-2", "label": "did"}]


def test_a_one_element_list_collapses_to_the_object():
    """Both spell the same thing, and the storage sees one convention."""
    out = canonical({"kind": "read_file",
                     "remind_feedback": [{"id": "rem-1", "label": "did"}]})
    assert out["remind_feedback"] == {"id": "rem-1", "label": "did"}


def test_normalize_keeps_a_list_through_the_action_seam():
    """A list survives the seam the engine repairs actions through."""
    out = normalize_action({"say": "s", "kind": "read_file", "path": "a.md",
                            "remind_feedback": [{"id": "rem-1", "label": "did"},
                                                {"id": "rem-2", "label": "didnt"}]})
    assert out["remind_feedback"] == [{"id": "rem-1", "label": "did"},
                                      {"id": "rem-2", "label": "didnt"}]


def test_two_fires_on_one_action_both_land_on_their_tallies(make_routine, scripted):
    """Two reminders match one action, and the next action's two labels each reach their own
    reminder."""
    d = make_routine(slug="fbl")
    set_capabilities(d, reminders="local")
    seed_local_reminders(d, [
        reminder(rid="rem-a", regex="^util:danger", desc="it wipes the workdir"),
        reminder(rid="rem-b", regex="^util:danger .*--wipe", desc="--wipe asks nothing")])
    replies = [util("danger", args=["--wipe"]),
               {"say": "Both labelled.", "kind": "read_file", "path": "state/notes.md",
                "remind_feedback": [{"id": "rem-a", "label": "would_have"},
                                    {"id": "rem-b", "label": "could_not"}]},
               finish()]
    ep, _events = finish_run(d, scripted, replies)
    tallies = {r.id: r.stats for r in store.load_local(d)[0]}
    assert tallies["rem-a"]["would_have"] == 1
    assert tallies["rem-b"]["could_not"] == 1
    shown = prompt_text(ep)
    assert "rem-a labelled would_have" in shown and "rem-b labelled could_not" in shown


def test_the_schema_itself_offers_both_shapes():
    """The schema is what a run reads before writing the field, so it describes both shapes,
    in one schema and not a `oneOf` that would put the entry's prose in the prompt twice."""
    field = ACTION_SCHEMA["properties"]["remind_feedback"]
    assert set(field["type"]) == {"object", "array"}, field["type"]
    assert "LIST" in field["description"]
    assert "oneOf" not in field


def test_labels_carried_as_a_list_are_not_asked_for_again(make_routine, scripted):
    """The nudge is for a fire nobody labelled: a list settles every id it names."""
    d = make_routine(slug="nudge")
    set_capabilities(d, reminders="local")
    seed_local_reminders(d, [reminder(rid="rem-a", regex="^util:danger", desc="one"),
                             reminder(rid="rem-b", regex="^util:danger", desc="two")])
    replies = [util("danger"),
               {**write_file("state/a.txt"),
                "remind_feedback": [{"id": "rem-a", "label": "would_have"},
                                    {"id": "rem-b", "label": "would_have"}]},
               write_file("state/b.txt"), write_file("state/c.txt"), write_file("state/d.txt"),
               finish()]
    ep, _events = finish_run(d, scripted, replies)
    assert "STILL unlabelled" not in prompt_text(ep)
