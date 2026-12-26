"""A run writing its own reminders: an op rides the action at no turn cost, it is applied after
that action's own hold check, the run is told what it did, and nothing already stored is lost."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

from helpers import prompt_text, reminder, seed_local_reminders, set_capabilities
from reminder_builders import (
    finish_run,
    observed,
    run_with_reminders,
    stream_rows,
)
from rsched.engine.asks import grantoverlay
from rsched.engine.reminders import ops
from rsched.engine.reminders.layer import ReminderState
from rsched.hooks import store as hookstore
from rsched.reminders import liveset, store
from rsched.reminders.checks import MAX_DESCRIPTION_CHARS
from scripted_endpoint import finish, util, write_file
from scripted_run import TS


def test_an_op_rides_the_action_at_no_turn_cost_and_cannot_hold_that_action(
        make_routine, scripted):
    """Ops are applied after the hold check, so a reminder never holds the action it rode
    on."""
    replies = [{**write_file("state/probe.txt", content="x"),
                "remind": {"op": "add", "regex": r"^write_file path=state/probe",
                           "description": "the sibling reads that file"}},
               finish()]
    d, ep, events = run_with_reminders(make_routine, scripted, replies)
    kinds = [o["kind"] for o in observed(events)]
    assert kinds == ["write_file"]                       # written, not held
    assert (d / "state" / "probe.txt").exists()
    saved, _ = store.load_local(d)
    assert len(saved) == 1 and saved[0].regex == r"^write_file path=state/probe"
    assert saved[0].created_run.endswith(TS)
    assert "[REMINDERS: added rem-" in prompt_text(ep)


def test_revise_and_delete_are_reported_back_to_the_run(make_routine, scripted):
    replies = [{**write_file("state/a.txt"),
                "remind": {"op": "revise", "id": "rem-p", "description": "sharper caution"}},
               {**write_file("state/b.txt"), "remind": {"op": "delete", "id": "rem-p"}},
               {**write_file("state/c.txt"), "remind": {"op": "delete", "id": "rem-gone"}},
               finish()]
    d, ep, _events = run_with_reminders(
        make_routine, scripted, replies,
        local=[reminder(rid="rem-p", regex="^util:danger", desc="vague")])
    assert store.load_local(d)[0] == []
    shown = prompt_text(ep)
    assert "rem-p revised (local, action)" in shown and "rem-p deleted (local)" in shown
    assert "no reminder 'rem-gone' is live" in shown


def test_a_fire_survives_a_later_definition_write_in_the_same_run(make_routine, scripted):
    """The tally belongs to the disk and the definitions to the live set, so a write that
    rewrites the file must not roll a fire counted this run back to its value at boot."""
    replies = [util("danger"),                      # HELD → rem-d.fires = 1 on disk
               {**write_file("state/a.txt"),        # a local ADD rewrites the whole file
                "remind": {"op": "add", "regex": "^util:other", "description": "another caution"}},
               {**write_file("state/b.txt"),        # …and so does a DELETE of an unrelated one
                "remind": {"op": "delete", "id": "rem-gone-too"}},
               finish()]
    d, _ep, _events = run_with_reminders(
        make_routine, scripted, replies,
        local=[reminder(rid="rem-d", regex="^util:danger", desc="it wipes the workdir"),
               reminder(rid="rem-gone-too", regex="^util:never", desc="deleted below")])
    saved = {r.id: r for r in store.load_local(d)[0]}
    assert saved["rem-d"].stats["fires"] == 1, "the hold's fire was rolled back"
    assert "rem-gone-too" not in saved
    assert [r.regex for r in saved.values() if r.id != "rem-d"] == ["^util:other"]


def test_revising_a_hook_whose_mute_expired_records_no_new_mute(tmp_path):
    """The stream's last row about an id is the latest fact, so a definition write must not
    repeat an earlier run's mute as if this run had decided it."""
    holder = tmp_path / "builder"
    (holder / "state").mkdir(parents=True)
    held = replace(reminder("rem-f", owner="watcher"), disposition=store.MUTE, muted_run="b:0")
    seed_local_reminders(holder, [held])
    loop = SimpleNamespace(
        reminders=ReminderState(live=[held]),
        ctx=SimpleNamespace(routine=SimpleNamespace(dir=holder, slug="builder"), run_id="b:1",
                            grants=None, server=SimpleNamespace(routines_home=tmp_path)))
    note = ops.apply_ops(loop, {"remind": {"op": "revise", "id": "rem-f",
                                           "description": "narrower"}}, 0.0)
    assert "rem-f revised" in note
    row = hookstore.read_hooks(tmp_path)[-1]
    assert (row.payload["description"], row.disposition) == ("narrower", "keep")


def test_a_retired_reminder_stops_holding_actions_in_the_same_run(make_routine, scripted):
    """Retiring a row takes it out of the live set on the turn it is retired, not at the
    next boot."""
    d = make_routine(slug="retire")
    set_capabilities(d, reminders="global")   # `dead` is the curator's, even on itself
    rid = f"rem-{TS}-1"
    replies = [{**write_file("state/a.txt", content="a"),
                "remind": {"op": "add", "regex": "^write_file path=state/b.txt",
                           "description": "it overwrites the file the next step reads"}},
               {**write_file("state/c.txt", content="c"),
                "remind": {"op": "dead", "id": rid, "target": "retire",
                           "description": "the predicate was fixed"}},
               write_file("state/b.txt", content="b"),
               finish()]
    ep, _events = finish_run(d, scripted, replies)

    text = prompt_text(ep)
    assert "marked DEAD" in text or "fires no more" in text
    assert "ACTION HELD" not in text.split("fires no more")[-1]
    assert (d / "state" / "b.txt").read_text() == "b"
    assert rid in store.read_dead(d)


def test_an_over_long_caution_keeps_its_turn_and_says_what_was_cut(make_routine, scripted):
    """The action runs, the store holds the caution cut to its cap, no validation error is
    recorded, and the observation quotes the text that did not reach the store."""
    tail = "and THIS last sentence is the part that gets cut."
    replies = [{**write_file("state/kept.txt", content="kept"),
                "remind": {"op": "add", "regex": "^shell: rm ",
                           "description": "y" * MAX_DESCRIPTION_CHARS + tail}},
               finish()]
    d, ep, events = run_with_reminders(make_routine, scripted, replies)
    assert (d / "state" / "kept.txt").read_text(encoding="utf-8") == "kept"
    assert [e for e in events if e["type"] == "error"] == []
    [stored] = store.load_local(d)[0]
    assert stored.description == "y" * MAX_DESCRIPTION_CHARS
    assert "kept the first" in prompt_text(ep) and tail in prompt_text(ep)


def test_deleting_your_own_reminder_is_a_later_row_that_empties_the_live_set(
        make_routine, scripted):
    """The stream is what a run is held by, so a deletion that did not reach it would bring the
    reminder back; it is a later fact about the id, and the row that defined it stays readable."""
    rid = f"rem-{TS}-1"
    replies = [{**write_file("state/a.txt", content="a"),
                "remind": {"op": "add", "regex": "^shell: rm -rf",
                           "description": "it removes a tree nothing restores"}},
               {**write_file("state/b.txt", content="b"), "remind": {"op": "delete", "id": rid}},
               finish()]
    d, ep, _events = run_with_reminders(make_routine, scripted, replies)

    assert f"{rid} deleted (local)" in prompt_text(ep)
    assert store.load_local(d)[0] == []
    assert rid not in liveset.definitions(d.parent, routine=d.name)
    wrote, removed = stream_rows(d.parent, rid)
    assert (wrote.disposition, wrote.trigger["regex"]) == ("keep", "^shell: rm -rf")
    assert removed.disposition == "remove"


def test_the_consoles_delete_reaches_the_stream_too(api_client, make_routine):
    """The user's own lever removes the reminder where a run reads it, as a later row, and
    leaves the other one untouched on both sides."""
    c, _tmp = api_client
    d = make_routine(slug="consoledel")
    doomed, kept = reminder("rem-1", "^shell: rm -rf"), reminder("rem-2", "^util:b")
    seed_local_reminders(d, [doomed, kept])

    assert c.delete("/api/routines/consoledel/reminders/rem-1").json() == {
        "ok": True, "remaining": 1}

    assert [r.id for r in store.load_local(d)[0]] == ["rem-2"]
    assert sorted(liveset.definitions(d.parent, routine="consoledel")) == ["rem-2"]
    assert [h.disposition for h in stream_rows(d.parent, "rem-1")] == ["keep", "remove"]
    assert [h.disposition for h in stream_rows(d.parent, "rem-2")] == ["keep"]


def test_a_grant_that_lands_mid_run_does_not_truncate_the_store(make_routine, scripted,
                                                                monkeypatch):
    """With the dial at `none` the set is not read at boot, so a `reminders:*` grant
    arriving mid-run re-reads it before the run's first write rebuilds the file from what it
    holds."""
    d = make_routine(slug="remr")
    set_capabilities(d, reminders="none")        # the config level: the layer is OFF at boot
    seed_local_reminders(d, [reminder(rid="rem-old-1", regex="^util:a", desc="from an earlier run",
                                      fires=3, would_have=2),
                             reminder(rid="rem-old-2", regex="^util:b", desc="also earlier")])

    def grant_at_boot(loop, pairs):              # stand in for the Decisions-page answer
        loop.ctx.granted_now = frozenset({"reminders:local"})
        grantoverlay.rebuild_policy(loop)

    monkeypatch.setattr(grantoverlay, "apply_deferred_decisions", grant_at_boot)
    monkeypatch.setattr("rsched.engine.loop.feeds.questions.collect_deferred_answers",
                        lambda *a, **k: [{"question": "may I?", "answer": "allow"}])
    replies = [{**write_file("state/a.txt"),
                "remind": {"op": "add", "regex": "^util:c", "description": "brand new"}},
               finish()]
    finish_run(d, scripted, replies)
    kept = {r.id: r for r in store.load_local(d)[0]}
    assert set(kept) >= {"rem-old-1", "rem-old-2"}
    assert kept["rem-old-1"].stats["fires"] == 3 and kept["rem-old-1"].stats["would_have"] == 2
    assert any(r.regex == "^util:c" for r in kept.values())      # …and the new one landed
