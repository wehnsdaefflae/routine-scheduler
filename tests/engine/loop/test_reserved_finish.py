"""The RESERVED FINISH TURN: the engine never ends a run the model could have ended itself. The
first budget violation buys one more turn that can only finish; a second one ends the run in the
engine's words; a raise that clears the violation gives the turn back."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from helpers import health_events, prompt_text
from rsched.core.actionkinds import ALWAYS_KINDS
from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.loop import finishreserve
from rsched.engine.loop.runtime import run_routine
from rsched.messages.inbox import file_message
from scripted_endpoint import finish, write_file
from scripted_run import TS, probe, run_scripted, scripted_server


def _steps(count: int) -> list[dict]:
    """`count` turns of real work, each on its own file so no repeat guard joins in."""
    return [write_file(f"state/p{i}.txt", say=f"Step {i}.") for i in range(count)]


def _engine_notes(events: list[dict]) -> list[dict]:
    return [e["payload"] for e in events
            if e["type"] == "user_injection" and e["payload"].get("source") == "engine"]


# ---- the turn itself -----------------------------------------------------------------------

@pytest.mark.parametrize("status", ["partial", "ok"])
def test_a_spent_budget_leaves_one_turn_to_finish_in(make_routine, scripted, status):
    """The run is told its budget is spent, on the record as well as in the prompt, and the
    ending the user reads is the model's own. The reserved turn is what makes the ending
    budget-forced, never the status: an `ok` written on it files `budget_exhausted` too."""
    d, ep, ended, run_dir, events = run_scripted(make_routine, scripted, [
        *_steps(3), finish(status, "Three of four files; resume at state/p3.txt."),
    ], budgets={"max_turns": 3})
    assert ended == status

    shown = ep.calls[3]["messages"][-1]["content"]
    assert "OBSERVATION (budget spent)" in shown and "This is your LAST turn" in shown
    assert "turn budget exhausted (3)" in shown
    [told] = [n for n in _engine_notes(events) if "(budget spent)" in n["text"]]
    assert told["text"] == shown and told["budget"] == "turns"

    fin = events[-1]["payload"]
    assert fin["authored"] is True and "resume at state/p3.txt" in fin["summary"]
    [row] = health_events(d.parent)
    assert (row["event"], row["status"], row["resource"], row["limit"]) == (
        "budget_exhausted", status, "turns", 3)
    spent = read_json(run_dir / "status.json")["budgets"]["spent"]
    assert spent["resource"] == "turns" and "turn budget exhausted" in spent["message"]


def test_a_claim_nothing_backs_is_recorded_on_the_reserved_turn_and_not_refused(make_routine,
                                                                               scripted):
    """Set aside there, the finish would lose the summary, so the claim goes on the record."""
    _d, _ep, ended, _run_dir, events = run_scripted(make_routine, scripted, [
        *_steps(1), finish(summary="Checked the feed and filed a report on the gap."),
    ], budgets={"max_turns": 1})
    assert ended == "ok" and events[-1]["payload"]["authored"] is True
    [said] = [e["payload"]["message"] for e in events if e["type"] == "error"]
    assert "claims report with no such action" in said


def test_a_reserved_turn_not_spent_on_a_finish_ends_the_run(make_routine, scripted):
    """The reserve is bounded: what the run asks for instead of finishing is not executed, and
    the next violation ends it `partial` in the engine's words — one turn past the ceiling,
    never two."""
    d, ep, status, run_dir, events = run_scripted(make_routine, scripted, [
        *_steps(2), write_file("state/after-the-wall.txt", say="One more anyway."),
        write_file("state/never-asked-for.txt", say="And another."),
    ], budgets={"max_turns": 2})
    assert status == "partial"
    assert len(ep.calls) == 3                      # two budgeted turns and the reserved one
    assert not (d / "state" / "after-the-wall.txt").exists()
    refused = [e["payload"] for e in events
               if e["type"] == "observation" and e["payload"].get("rejected")]
    assert len(refused) == 1 and "executes nothing but `finish`" in refused[0]["reason"]

    fin = events[-1]
    assert fin["type"] == "finish" and fin["turns"] == 3
    assert fin["payload"]["authored"] is False
    assert "Run stopped by the engine: turn budget exhausted" in fin["payload"]["summary"]
    # the lifecycle state folds partial into finished; `outcome` keeps the two apart
    st = read_json(run_dir / "status.json")
    assert st["state"] == "finished" and st["outcome"] == "partial"
    assert [r["event"] for r in health_events(d.parent)] == ["budget_exhausted"]


def test_a_message_landing_on_the_reserved_turn_stays_queued(make_routine, scripted):
    """The reserved turn cannot be deferred, so the finish goes through and its summary says the
    message was not delivered; the message itself waits for the next leg."""
    d = make_routine(slug="finrace", budgets={"max_turns": 1})

    def racing_finish():
        file_message(d, "too late for this run", via="web")
        return finish(status="partial", summary="out of budget")

    scripted([probe(), racing_finish])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "partial"
    result = (run_dir / "result.md").read_text(encoding="utf-8")
    assert result.startswith("out of budget")
    assert "it stays queued and opens the next run/reply" in result
    assert any(p.name.startswith("msg-") for p in (d / "inbox").iterdir())


def test_the_reserved_turn_puts_the_finish_only_grammar_back():
    """A repeat streak sheds the action grammar, for the next turns or for good. The reserved
    turn exists to impose the finish-only grammar, so it re-arms both."""
    loop = SimpleNamespace(messages=[], _schema_off=True, _shed_schema_turns=2,
                           action_schema=None, _finish_reserved=False, _budget_spent=None,
                           ctx=SimpleNamespace(transcript=SimpleNamespace(
                               event=lambda *a, **k: None)))
    finishreserve.reserve(loop, {"resource": "turns", "limit": 3,
                                 "message": "turn budget exhausted (3)"})
    assert loop._schema_off is False and loop._shed_schema_turns == 0
    assert set(loop.action_schema["properties"]["kind"]["enum"]) == {"finish", *ALWAYS_KINDS}


# ---- a raise gives it back -----------------------------------------------------------------

def _raising(run_dir, action: dict, *, to: int):
    """A scripted reply that raises `max_turns` WHILE it is being asked for: the web layer's
    half of a live config change is this control.json, which the engine only reads."""
    def reply():
        atomic_write_json(run_dir / "control.json",
                          {"config_change": {"ts": "t-raise", "fields": ["budgets"],
                                             "values": {"budgets": {"max_turns": to}}}})
        return action
    return reply


@pytest.mark.parametrize(("start", "to", "reserved", "withdrawn"), [
    pytest.param(2, 12, True, True, id="raised-past-the-violation"),
    pytest.param(2, 2, True, False, id="still-spent"),
    pytest.param(10, 20, False, False, id="never-spent"),
])
def test_only_a_raise_that_clears_the_violation_withdraws_the_reserve(
        make_routine, scripted, start, to, reserved, withdrawn):
    """A raise adopted at the boundary of the reserved turn puts the run back to work and says
    so. One that leaves the budget spent changes nothing, or a patch by one would walk past any
    ceiling; and a run that was never over has no reserve to give back."""
    d = make_routine(slug="raised", budgets={"max_turns": start})
    run_dir = d / "runs" / TS
    run_dir.mkdir(parents=True)
    ep = scripted([write_file("state/a.txt"),
                   _raising(run_dir, write_file("state/b.txt"), to=to),
                   *([write_file("state/c.txt")] if withdrawn else []),
                   finish(summary="Ending here.")])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"
    assert (d / "state" / "c.txt").exists() is withdrawn
    shown = prompt_text(ep)
    assert ("This is your LAST turn" in shown) is reserved
    assert ("reserved finish turn is withdrawn" in shown) is withdrawn
    exhausted = health_events(d.parent, event="budget_exhausted")
    assert bool(exhausted) is (reserved and not withdrawn)
