"""The RESERVED FINISH TURN — its cause on the record, and its guard edges."""

import json
from types import SimpleNamespace

from helpers import health_events, server_for
from rsched.engine.loop.runtime import run_routine
from scripted_endpoint import finish, write_file

TS = "20260708-070000"


def test_budget_exhausted_names_the_budget_that_spent_the_run(make_routine, scripted, tmp_path):
    d = make_routine(slug="whichbudget", budgets={"max_turns": 3})
    scripted([*[write_file(f"state/p{i}.txt", say=f"Step {i}.") for i in range(3)],
              finish("partial", "three files in, resume at p3")])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)

    assert status == "partial"
    rows = health_events(tmp_path / "routines", event="budget_exhausted")
    assert len(rows) == 1
    assert rows[0]["resource"] == "turns" and rows[0]["limit"] == 3
    assert rows[0]["status"] == "partial"
    # …and status.json says the same thing in the same fields
    spent = json.loads((run_dir / "status.json").read_text())["budgets"]["spent"]
    assert spent["resource"] == "turns" and "turn budget exhausted" in spent["message"]


def test_the_reserved_turn_is_on_the_record_even_when_the_run_finishes_ok(
        make_routine, scripted, tmp_path):
    """The reserved turn is what decides, not the status. A run that spends it and still says
    `ok` was ended by a budget just as much, and used to leave no health event at all — 11
    such runs since 09-01, so the fleet's budget-forced endings read as fewer than they are.
    """
    d = make_routine(slug="okbudget", budgets={"max_turns": 2})
    scripted([*[write_file(f"state/p{i}.txt", say=f"Step {i}.") for i in range(2)],
              finish("ok", "everything asked for is done")])
    status, _run_dir = run_routine(d, server_for(d), run_ts=TS)

    assert status == "ok"
    rows = health_events(tmp_path / "routines", event="budget_exhausted")
    assert len(rows) == 1 and rows[0]["status"] == "ok" and rows[0]["resource"] == "turns"


def test_the_violation_is_a_transcript_event_not_only_a_message(make_routine, scripted,
                                                                tmp_path):
    from rsched.runs.transcript import read_events

    d = make_routine(slug="budevent", budgets={"max_turns": 2})
    scripted([*[write_file(f"state/p{i}.txt", say=f"Step {i}.") for i in range(2)],
              finish("partial", "stopped")])
    _status, run_dir = run_routine(d, server_for(d), run_ts=TS)

    events, _ = read_events(run_dir / "transcript.jsonl")
    notes = [e["payload"]["text"] for e in events
             if e["type"] == "user_injection" and e["payload"].get("source") == "engine"]
    assert any("OBSERVATION (budget spent)" in t and "turn budget exhausted" in t for t in notes)


def test_a_non_finish_on_the_reserved_turn_is_not_executed(make_routine, scripted, tmp_path):
    """"This is your LAST turn — the engine executes nothing else" was only a promise."""
    from rsched.runs.transcript import read_events

    d = make_routine(slug="reservedkind", budgets={"max_turns": 2})
    ep = scripted([*[write_file(f"state/p{i}.txt", say=f"Step {i}.") for i in range(2)],
                   write_file("state/after-the-wall.txt", say="One more anyway.")])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)

    assert status == "partial"
    assert not (d / "state" / "after-the-wall.txt").exists()
    assert len(ep.calls) == 3          # 2 budgeted turns + the reserved one, and no more
    events, _ = read_events(run_dir / "transcript.jsonl")
    refused = [e["payload"] for e in events
               if e["type"] == "observation" and e["payload"].get("rejected")]
    assert refused and "executes nothing but `finish`" in refused[-1]["reason"]


def test_reserve_finish_clears_a_shed_schema(make_routine):
    """A repeat streak sheds the action grammar for the next turns (`_shed_schema_turns`).
    The reserved turn re-armed `_schema_off` but not that counter, so a reserved turn landing
    right after a repeat warning ran WITHOUT the finish-only grammar it exists to impose.
    """
    from rsched.engine.loop import loopnudge

    loop = SimpleNamespace(messages=[], _schema_off=True, _shed_schema_turns=2,
                           action_schema=None, _finish_reserved=False, _budget_spent=None,
                           ctx=SimpleNamespace(transcript=SimpleNamespace(
                               event=lambda *a, **k: None)))
    loopnudge.reserve_finish(loop, {"resource": "turns", "limit": 3,
                                    "message": "turn budget exhausted (3)"})

    assert loop._finish_reserved is True
    assert loop._schema_off is False and loop._shed_schema_turns == 0
    assert loop._budget_spent["resource"] == "turns"
    assert "turn budget exhausted (3)" in loop.messages[-1]["content"]
