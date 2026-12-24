"""A consequence reminder holds EVERY action its condition matches; only the re-emit of the held
action runs (F1026's answer: "Reminders should fire as often as their condition is satisfied")."""

from __future__ import annotations

from helpers import reminder, seed_local_reminders, server_for, set_capabilities
from rsched.engine.loop.runtime import run_routine
from rsched.reminders import reminders as store
from rsched.runs.transcript import read_events
from scripted_endpoint import finish, write_file

TS = "20260905-090000"


def _run(make_routine, scripted, replies, *, local=()):
    d = make_routine(slug="remonce")
    set_capabilities(d, reminders="local")
    seed_local_reminders(d, list(local), {})
    ep = scripted(replies)
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    return d, ep, status, read_events(run_dir / "transcript.jsonl")[0]


def _holds(events):
    return [e["payload"] for e in events if e["type"] == "observation"
            and e["payload"].get("kind") == "reminder_hold"]


def test_a_reminder_holds_a_reworded_action_and_the_same_action_later(make_routine, scripted):
    """The re-emit of a held action is its one confirmation and runs; a REWORDED action, or the
    same one again after it ran, meets the caution again — each is its condition satisfied anew.
    Every hold is a fire, and every fire owes a label."""
    d, _ep, status, events = _run(
        make_routine, scripted,
        [write_file("state/probe.txt", content="one"),
         write_file("state/probe.txt", content="one"),
         write_file("state/probe-2.txt", content="two"),
         write_file("state/probe-2.txt", content="two"),
         write_file("state/probe.txt", content="three"),
         write_file("state/probe.txt", content="three"),
         finish()],
        local=[reminder(rid="rem-p", regex=r"^write_file path=state/probe", desc="clobbers")])
    assert len(_holds(events)) == 3 and status == "ok"
    assert (d / "state" / "probe.txt").read_text(encoding="utf-8") == "three"
    assert (d / "state" / "probe-2.txt").read_text(encoding="utf-8") == "two"
    assert store.load_local(d)[0][0].stats["fires"] == 3


def test_one_hold_names_every_caution_the_action_meets(make_routine, scripted):
    """However many reminders match, the model is stopped once, and that hold names each of
    them; its re-emit runs past all of them together."""
    d, _ep, _status, events = _run(
        make_routine, scripted,
        [write_file("state/b.txt", content="2"),
         write_file("state/b.txt", content="2"),
         finish()],
        local=[reminder(rid="rem-any", regex=r"^write_file path=state/", desc="any state"),
               reminder(rid="rem-b", regex=r"^write_file path=state/b", desc="b is shared")])
    assert [[r["id"] for r in h["reminders"]] for h in _holds(events)] == [["rem-any", "rem-b"]]
    assert (d / "state" / "b.txt").read_text(encoding="utf-8") == "2"
