"""A REPLAYED observation keeps the tails that rode it, byte for byte and in order: the prompt a
resumed leg builds is the one the provider has cached (D245)."""

from __future__ import annotations

from helpers import server_for, set_capabilities
from rsched.engine.loop.history import replay_messages
from rsched.engine.loop.runtime import run_routine
from rsched.engine.observations.render import tails_of, with_tails
from rsched.runs.transcript import read_events
from scripted_endpoint import finish, write_file

TS = "20260708-070000"


def _user(messages: list[dict]) -> list[str]:
    return [str(m["content"]) for m in messages if m.get("role") == "user"]


def _wrote() -> dict:
    """A complete write_file observation: the suite fails a renderer that finds a key missing."""
    return {"kind": "write_file", "path": "state/a.txt", "bytes": 1}


def test_an_observation_that_carried_a_reminder_tail_replays_with_it(make_routine, scripted):
    """End to end: the observation carries the reminder note and the budget remainder."""
    d = make_routine(slug="tailr")
    set_capabilities(d, reminders="local")
    ep = scripted([{**write_file("state/probe.txt", content="x"),
                    "remind": {"op": "add", "regex": "^util:ghost",
                               "description": "it wipes the shared workdir"}},
                   finish()])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"

    live = _user(ep.calls[-1]["messages"])[-1]
    assert "[REMINDERS: added rem-" in live, "the live leg never read a reminder tail"

    events, _ = read_events(run_dir / "transcript.jsonl")
    replayed = _user(replay_messages(events)[0])[-1]
    assert "[REMINDERS: added rem-" in replayed, \
        "the replayed observation lost the reminder tail the model was shown"
    assert replayed == live


def test_two_tails_replay_in_the_order_they_rode_the_message():
    """One recorded string, so no second mechanism can order them otherwise."""
    tails = "\n[REMINDERS: added rem-1]\n[BUDGET LEFT: 3 of 60 turns]"
    payload = with_tails(_wrote(), tails)
    content = _user(replay_messages([{"type": "observation", "payload": payload}])[0])[0]

    assert content.endswith(tails)
    assert content.index("[REMINDERS:") < content.index("[BUDGET LEFT:")


def test_an_observation_that_carried_no_tail_replays_exactly_as_before():
    """No key, no trailing newline."""
    payload = _wrote()
    assert with_tails(payload, "") == payload
    assert tails_of(payload) == ""
    plain = _user(replay_messages([{"type": "observation", "payload": payload}])[0])[0]
    assert not plain.endswith("\n")
