"""The hold itself, through a real run: a matching action is stopped before it runs, sending it
again is the confirmation that runs it, and a held action counts as nothing done."""

from __future__ import annotations

import json

import yaml

from helpers import prompt_text, reminder, seed_local_reminders, server_for, set_capabilities
from reminder_builders import (
    finish_run,
    observed,
    reminder_holds,
    run_with_reminders,
)
from rsched.engine.asks import grantoverlay
from rsched.reminders import curated, dead, store
from scripted_endpoint import finish, util, write_file


def test_a_matching_action_is_held_before_it_runs_and_re_emitting_it_proceeds(
        make_routine, scripted):
    """The first write must leave no file behind and the identical second one must go
    through: re-emitting the held action is the confirmation."""
    caution = "state/probe.txt is the sibling routine's input — writing it clobbers their run"
    replies = [write_file("state/probe.txt", content="one"),
               write_file("state/probe.txt", content="one"),
               finish()]
    d, ep, events = run_with_reminders(
        make_routine, scripted, replies,
        local=[reminder(rid="rem-p", regex=r"^write_file path=state/probe", desc=caution)])

    holds = reminder_holds(events)
    assert len(holds) == 1
    assert holds[0]["action"] == "write_file path=state/probe.txt"
    assert holds[0]["reminders"][0]["id"] == "rem-p"
    assert (d / "state" / "probe.txt").read_text(encoding="utf-8") == "one"   # the SECOND write
    shown = prompt_text(ep)
    assert "ACTION HELD" in shown and caution in shown and "remind_feedback" in shown
    # the fire is counted — it is the denominator the tally is read against
    assert store.load_local(d)[0][0].stats["fires"] == 1


def test_a_reminder_holds_a_reworded_action_and_the_same_action_later(make_routine, scripted):
    """A reworded action, or the same one again after it ran, satisfies the condition anew
    and is held anew; every hold is a fire."""
    replies = [write_file("state/probe.txt", content="one"),
               write_file("state/probe.txt", content="one"),
               write_file("state/probe-2.txt", content="two"),
               write_file("state/probe-2.txt", content="two"),
               write_file("state/probe.txt", content="three"),
               write_file("state/probe.txt", content="three"),
               finish()]
    d, _ep, events = run_with_reminders(
        make_routine, scripted, replies,
        local=[reminder(rid="rem-p", regex=r"^write_file path=state/probe", desc="clobbers")])
    assert len(reminder_holds(events)) == 3
    assert (d / "state" / "probe.txt").read_text(encoding="utf-8") == "three"
    assert (d / "state" / "probe-2.txt").read_text(encoding="utf-8") == "two"
    assert store.load_local(d)[0][0].stats["fires"] == 3


def test_one_hold_names_every_caution_the_action_meets(make_routine, scripted):
    """However many reminders match, the model is stopped once, and that hold names each of
    them; its re-emit runs past all of them together."""
    replies = [write_file("state/b.txt", content="2"),
               write_file("state/b.txt", content="2"),
               finish()]
    d, _ep, events = run_with_reminders(
        make_routine, scripted, replies,
        local=[reminder(rid="rem-any", regex=r"^write_file path=state/", desc="any state"),
               reminder(rid="rem-b", regex=r"^write_file path=state/b", desc="b is shared")])
    assert [[r["id"] for r in h["reminders"]] for h in reminder_holds(events)] == [["rem-any", "rem-b"]]
    assert (d / "state" / "b.txt").read_text(encoding="utf-8") == "2"


def test_a_hold_does_not_spend_an_allow_once_grant(make_routine, scripted, monkeypatch):
    """A once-grant is spent by use and not by attempt; spending it on the hold would deny
    the re-emitted action the hold asked for."""
    seen: list[str] = []
    real = grantoverlay.consume_once_grants

    def spy(loop, action, obs):
        seen.append(action["kind"])
        return real(loop, action, obs)

    monkeypatch.setattr(grantoverlay, "consume_once_grants", spy)
    replies = [util("danger"), util("danger"), finish()]
    _d, _ep, events = run_with_reminders(
        make_routine, scripted, replies,
        local=[reminder(rid="rem-h", regex="^util:danger", desc="it wipes things")])
    kinds = [o["kind"] for o in observed(events)]
    assert kinds == ["reminder_hold", "util"]
    assert seen == ["util"], "the once-grant boundary must not see the HELD action"


def test_a_hold_alone_does_not_ground_a_finish(make_routine, scripted):
    """A held action executed nothing, so a finish after nothing else is still refused as
    unfounded."""
    replies = [util("danger"), finish(), write_file("state/real.txt"), finish()]
    d, _ep, events = run_with_reminders(
        make_routine, scripted, replies,
        local=[reminder(rid="rem-g", regex="^util:danger", desc="it wipes the workdir")])
    rejected = [o for o in observed(events) if o.get("rejected")]
    assert rejected, "finish(ok) after nothing but a hold must be refused"
    assert (d / "state" / "real.txt").exists()      # the run went on and did real work


def test_a_listed_reminder_holds_for_a_routine_whose_settings_list_it(make_routine, scripted):
    d = make_routine(slug="lister")
    set_capabilities(d, reminders="local")
    raw = yaml.safe_load((d / "routine.yaml").read_text(encoding="utf-8"))
    raw["shared_reminders"] = ["rem-kind"]
    (d / "routine.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    curated.write_global(server_for(d).reminders_home, reminder(
        rid="rem-kind", regex="^util:danger", desc="a caution for this kind of work",
        scope="global", reach="listed"))
    replies = [util("danger"), write_file("state/x.txt"), finish()]
    _ep, events = finish_run(d, scripted, replies)
    holds = reminder_holds(events)
    assert [h["reminders"][0]["id"] for h in holds] == ["rem-kind"]


def test_a_dead_row_does_not_hold_the_holders_own_action(make_routine, scripted):
    """A retired row is not matched, not held and not counted."""
    b = make_routine(slug="holder")
    set_capabilities(b, reminders="local")
    seed_local_reminders(b, [reminder("rem-20260921-024619-1", "^util:danger", fires=22, could_not=8)])
    dead.annotate(b, "rem-20260921-024619-1", by="rules-review", reason="disproved",
                  at="2026-11-02")
    replies = [util("danger"), finish()]
    _ep, events = finish_run(b, scripted, replies)

    assert reminder_holds(events) == []
    held, _ = store.load_local(b)
    assert held[0].stats["fires"] == 22                  # not even a fire was counted


def test_editing_the_store_file_changes_no_pattern(make_routine, scripted):
    """Definitions are served from the hook stream, so a hand edit of `state/reminders.json`
    can neither aim a caution elsewhere nor add one; the tally in that file is still counted."""
    d = make_routine(slug="edited")
    set_capabilities(d, reminders="local")
    seed_local_reminders(d, [reminder("rem-s", "^util:danger", "the stream's wording", fires=4)])
    path = store.local_path(d)
    doc = json.loads(path.read_text(encoding="utf-8"))
    row = doc["reminders"][0]
    row.update(regex="^write_file", description="the edited wording")
    doc["reminders"].append({**row, "id": "rem-added"})
    path.write_text(json.dumps(doc), encoding="utf-8")

    replies = [write_file("state/a.txt", content="a"), util("danger"), finish()]
    _ep, events = finish_run(d, scripted, replies)

    [held] = reminder_holds(events)
    assert (d / "state" / "a.txt").exists() and held["action"].startswith("util:danger")
    assert [r["description"] for r in held["reminders"]] == ["the stream's wording"]
    assert {r.id: r.stats["fires"] for r in store.load_local(d)[0]}["rem-s"] == 5


def test_a_hold_shows_the_reminder_its_own_record_when_the_pattern_looks_too_broad(
        make_routine, scripted):
    """The hold is where the evidence against a pattern belongs: `remind` rides that same
    turn, so the run can narrow or drop it at no cost."""
    replies = [util("danger"),
               {**write_file("state/other.txt", content="x"),
                "remind_feedback": {"id": "rem-broad", "label": "could_not"}},
               finish()]
    _d, ep, _events = run_with_reminders(
        make_routine, scripted, replies,
        local=[reminder(rid="rem-broad", regex="^util:danger", desc="it wipes the workdir",
                        fires=7, could_not=5, would_have=1)])
    shown = prompt_text(ep)
    assert "THIS REMINDER'S OWN RECORD" in shown
    # the fire this hold just recorded is included — the tally the model reads is current
    assert "8 fires" in shown and "5 `could_not`" in shown
    assert "revise its regex or delete it" in shown


def test_a_working_reminder_holds_without_the_prune_line(make_routine, scripted):
    replies = [util("danger"),
               {**write_file("state/other.txt", content="x"),
                "remind_feedback": {"id": "rem-good", "label": "would_have"}},
               finish()]
    _d, ep, _events = run_with_reminders(
        make_routine, scripted, replies,
        local=[reminder(rid="rem-good", regex="^util:danger", desc="it wipes the workdir",
                        fires=7, would_have=5, could_not=1)])
    shown = prompt_text(ep)
    assert "ACTION HELD" in shown
    assert "THIS REMINDER'S OWN RECORD" not in shown
