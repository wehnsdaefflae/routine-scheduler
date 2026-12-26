"""Writing a reminder into another routine's store: any routine may set one, the target disposes of
it, and only a curator may retire a row there, whether or not that routine still runs."""

from __future__ import annotations

import json

import pytest

from helpers import prompt_text, reminder, seed_local_reminders, set_capabilities
from reminder_builders import (
    finish_run,
    reminder_holds,
    routine_holding,
    stream_rows,
)
from rsched.reminders import liveset, store
from scripted_endpoint import finish, util, write_file

CURATOR = "rules-review"

#: Rows a curator had to dispose of: the store holding each, its id, pattern, tally and reason.
#: The one that never fired has no evidence to keep and is deleted.
ROWS = [
    ("voice-model-trainer", "rem-20260923-023351-1", "^util:remote train ",
     {"fires": 3, "could_not": 1}, "premise disproved at the source"),
    ("funscript-trainer", "rem-20260921-024619-1", "^util:remote ",
     {"fires": 22, "could_not": 8, "would_have": 6, "didnt": 4},
     "premise disproved at the source; 22 holds, 8 could_not"),
    ("birthday-admin", "rem-20260913-095300-1", "^util:mail send ",
     {"fires": 4, "didnt": 2}, "redundant with a shared reminder"),
    ("funscript-trainer", "rem-20261002-180000-1", "^script:nothing ",
     {}, "0 holds, 0 matches"),
]


def _run_as(make_routine, scripted, slug, op, *, dial="local"):
    """Run routine `slug` with one action carrying the `remind` op: (its dir, what it was shown)."""
    d = make_routine(slug=slug)
    set_capabilities(d, reminders=dial)
    ep, _events = finish_run(d, scripted, [{**write_file("state/x.txt"), "remind": op}, finish()])
    return d, prompt_text(ep)


def _meet_a_foreign_hook(make_routine, scripted, disposition, *later, owner="setter"):
    """Run a routine held by a hook `owner` set on it, answering with `disposition` and then
    `later`: (its dir, what it was shown, the events)."""
    d = make_routine(slug="receiver")
    set_capabilities(d, reminders="local")
    seed_local_reminders(d, [reminder("rem-fo", desc="it wipes the shared store", owner=owner)])
    feedback = {"id": "rem-fo", "label": "could_not",
                **({"disposition": disposition} if disposition else {})}
    ep, events = finish_run(d, scripted, [
        util("danger"), {**write_file("state/x.txt"), "remind_feedback": feedback}, *later,
        finish()])
    return d, prompt_text(ep), events


def test_a_hook_set_on_another_routine_lands_in_that_routines_store(make_routine, scripted):
    """The setter does not take it on itself: a caution about the target's actions cannot fire
    anywhere else."""
    b = make_routine(slug="receiver")
    a, shown = _run_as(make_routine, scripted, "setter", {
        "op": "add", "target": "receiver", "regex": "^shell: git push",
        "description": "it publishes the moment it runs"})
    assert [(r.regex, r.owner, r.kind) for r in store.load_local(b)[0]] == [
        ("^shell: git push", "setter", "action")]
    assert store.load_local(a)[0] == []
    assert "set rem-" in shown and "on receiver" in shown


def test_the_target_is_told_who_set_the_hook_and_offered_the_disposition(make_routine, scripted):
    """A foreign caution is the holder's to keep, mute or remove, so the hold names its owner
    and the three words."""
    _d, shown, events = _meet_a_foreign_hook(make_routine, scripted, "")
    [held] = reminder_holds(events)
    assert held["reminders"][0]["owner"] == "setter"
    assert "SET BY `setter`, not by you" in shown
    assert all(word in shown for word in ("keep", "mute", "remove"))


def test_a_removal_deletes_the_hook_remembers_the_refusal_and_reaches_the_stream(
        make_routine, scripted):
    """`remove` is the one disposition that takes the definition away, in the store and in the
    stream a run is held by."""
    d, shown, _events = _meet_a_foreign_hook(make_routine, scripted, "remove")
    assert store.load_local(d)[0] == []
    assert store.load_refused(d) == [{"owner": "setter", "regex": "^util:danger",
                                      "kind": "action"}]
    assert "rem-fo" not in liveset.definitions(d.parent, routine="receiver")
    assert "REMOVED (set by setter)" in shown


def test_a_mute_keeps_the_hook_and_is_a_later_row_on_the_stream(make_routine, scripted):
    """The definition stays for its owner to see, through a further write in the same run, and
    the target's say is a row about the same id addressed to the target."""
    d, _shown, _events = _meet_a_foreign_hook(
        make_routine, scripted, "mute",
        {**write_file("state/y.txt"),
         "remind": {"op": "add", "regex": "^util:other", "description": "mine"}})
    assert {r.id: r.disposition for r in store.load_local(d)[0]}["rem-fo"] == "mute"
    last = stream_rows(d.parent, "rem-fo")[-1]
    assert (last.disposition, last.addressee) == ("mute", "routine:receiver")


def test_a_disposition_on_your_own_reminder_is_refused(make_routine, scripted):
    """Your own reminder is deleted by an op; a disposition is the answer to somebody else's."""
    d, shown, _events = _meet_a_foreign_hook(make_routine, scripted, "remove", owner="")
    assert [r.id for r in store.load_local(d)[0]] == ["rem-fo"]
    assert "is your own reminder" in shown


def test_the_owner_cannot_set_a_pattern_the_target_removed(make_routine, scripted):
    """The target's removal stands over its owner's wish, and the owner is told."""
    b = make_routine(slug="receiver")
    seed_local_reminders(b, [], {}, [{"owner": "setter", "regex": "^shell: git push",
                                      "kind": "action"}])
    _a, shown = _run_as(make_routine, scripted, "setter", {
        "op": "add", "target": "receiver", "regex": "^shell: git push", "description": "again"})
    assert store.load_local(b)[0] == []
    assert "removed that hook before" in shown


@pytest.mark.parametrize("op", [
    {"op": "add", "regex": "^util:x", "description": "d"},
    {"op": "dead", "id": "rem-1", "description": "r"}], ids=["add", "dead"])
def test_a_target_that_is_not_installed_is_reported(make_routine, scripted, op):
    """An op that reached nobody says so."""
    _d, shown = _run_as(make_routine, scripted, CURATOR, {**op, "target": "ghost-routine"},
                        dial="global")
    assert "no routine 'ghost-routine' is installed" in shown


def test_one_run_disposes_of_rows_in_stores_it_does_not_own(make_routine, scripted, tmp_path):
    """Retired rows keep every count and the reason they were retired for; a row with no
    evidence is deleted outright."""
    a = make_routine(slug=CURATOR)
    set_capabilities(a, reminders="global")
    held = {}
    for slug, rid, regex, stats, _why in ROWS:
        held.setdefault(slug, []).append(reminder(rid, regex, **stats))
    holders = {slug: routine_holding(tmp_path, slug, rows) for slug, rows in held.items()}
    replies = [{**write_file(f"state/{n}.txt"),
                "remind": {"op": "dead" if stats else "delete", "target": slug, "id": rid,
                           "description": why}}
               for n, (slug, rid, _regex, stats, why) in enumerate(ROWS)]
    ep, _events = finish_run(a, scripted, [*replies, finish()])

    for slug, rid, _regex, stats, why in ROWS:
        rows = {r.id: r for r in store.load_local(holders[slug])[0]}
        if not stats:
            assert rid not in rows
            continue
        assert rows[rid].stats == {**store.blank_stats(), **stats}
        mark = store.read_dead(holders[slug])[rid]
        assert (mark["by"], mark["reason"]) == (CURATOR, why)
    assert "marked DEAD" in prompt_text(ep) and "deleted" in prompt_text(ep)


def test_a_row_retired_from_outside_no_longer_holds_even_when_its_store_row_is_gone(
        make_routine, scripted, tmp_path):
    """The retirement is an annotation on the stream and the console still lists the row with
    its tally, so it is the live set that must leave it out. The holder is disabled: a row in a
    routine that never runs is retired all the same."""
    rid = "rem-20260921-024619-1"
    holder = routine_holding(tmp_path, "funscript-trainer",
                             [reminder(rid, "^util:remote ", fires=22)], enabled=False)
    _run_as(make_routine, scripted, CURATOR, {
        "op": "dead", "target": "funscript-trainer", "id": rid, "description": "disproved"},
        dial="global")

    last = stream_rows(holder.parent, rid)[-1]
    assert (last.disposition, last.addressee) == ("dead", "routine:funscript-trainer")
    home = tmp_path / "lib" / "reminders"
    assert liveset.active(holder, home, "local", run_id="funscript-trainer:2") == []
    [shown] = liveset.read_local(holder.parent, holder)[0]
    assert (shown.id, shown.stats["fires"]) == (rid, 22)
    path = store.local_path(holder)
    raw = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**raw, "reminders": []}), encoding="utf-8")
    assert liveset.active(holder, home, "local", run_id="funscript-trainer:3") == []


def test_a_routine_without_the_curator_dial_cannot_retire_a_row(make_routine, scripted, tmp_path):
    """The refusal names whose setting it is and the request that would change it."""
    holder = routine_holding(tmp_path, "birthday-admin", [reminder("rem-1", "^util:mail send ")])
    _d, shown = _run_as(make_routine, scripted, CURATOR, {
        "op": "dead", "target": "birthday-admin", "id": "rem-1", "description": "redundant"})
    assert store.read_dead(holder) == {}
    assert "curator's setting" in shown and "reminders:global" in shown


def test_a_row_the_target_does_not_hold_is_reported(make_routine, scripted, tmp_path):
    """A mistyped id is not silence."""
    routine_holding(tmp_path, "birthday-admin", [reminder("rem-1", "^util:x")])
    _d, shown = _run_as(make_routine, scripted, CURATOR, {
        "op": "dead", "target": "birthday-admin", "id": "rem-nope", "description": "whatever"},
        dial="global")
    assert "does not hold" in shown
