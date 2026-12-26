"""A reply that carried several actions is ONE turn to the readers of its transcript."""

from __future__ import annotations

import json

import pytest

from rsched.endpoints.base import Completion
from rsched.engine.loop.history import replay_messages
from rsched.readmodels.run_view.phases import phase_stats
from scripted_endpoint import finish, write_file
from scripted_run import run_scripted


@pytest.fixture
def chained(make_routine, scripted):
    """A run whose first reply wrote three files, as (its run dir, its events)."""
    writes = [write_file(f"state/{name}.txt", content=name) for name in "abc"]
    three = Completion(text="\n".join(json.dumps(a) for a in writes[:-1]), parsed=writes[-1],
                       usage={"in": 1, "out": 1})
    _, _, status, run_dir, events = run_scripted(make_routine, scripted,
                                                 [three, finish(summary="done")])
    assert status == "ok"
    return run_dir, events


def test_a_resumed_leg_replays_every_action_in_order(chained):
    """Three actions, three observations, alternating as the live turn appended them, or the next
    leg reads a history that never happened. Each action keeps a record of its own, because rule
    assists read the written paths off them."""
    messages, last_turn, records = replay_messages(chained[1])
    actions = [json.loads(m["content"]) for m in messages if m["role"] == "assistant"]
    assert [a["kind"] for a in actions] == ["write_file", "write_file", "write_file", "finish"]
    assert [a.get("path") for a in actions[:3]] == ["state/a.txt", "state/b.txt", "state/c.txt"]
    assert [m["role"] for m in messages][:6] == ["assistant", "user"] * 3
    assert last_turn == 2
    assert [r["turn"] for r in records] == [1, 1, 1, 2]


def test_the_phase_rail_counts_turns_not_actions(chained):
    assert sum(row["turns"] for row in phase_stats(chained[0])) == 2
