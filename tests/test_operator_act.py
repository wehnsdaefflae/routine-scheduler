"""A goal waiting on the OPERATOR is accounted as `do: <his act>; why: <context>` — his card."""

from __future__ import annotations

from helpers import server_for
from rsched.core.paths import atomic_write_json
from rsched.engine.finish import accounting
from rsched.engine.goals import obligations
from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events
from scripted_endpoint import finish

GOALS = [{"id": "b1", "stage": "", "text": "the image is visible in /api/status"},
         {"id": "b2", "stage": "", "text": "the cut is approved"}]

#: The opening of a real `waits on operator` account (scheduler-builder, goal b9) that left the
#: operator asking what it wanted: its evidence, with his act buried in a quote of his own answer.
NARRATED = ("b1 waits on operator: nothing is left for me to build and no run can build an "
            "image. Measured TWICE today: /opt/rsched-image/ does not exist")
INSTRUCTED = ("b1 waits on operator: do: rebuild the engine image — `docker compose build "
              "rsched`, then `docker compose up -d rsched`; why: a restart reuses the old image")


def _found(*entries: str) -> dict[str, list[str]]:
    return accounting.problems(accounting.parse(list(entries)), GOALS, [],
                               waits=accounting.waits(list(entries)))


def test_a_narrated_account_waiting_on_the_operator_is_refused_with_the_form_to_use():
    [why] = _found(NARRATED, "b2 met: he approved it in chat")["refused"]
    assert why.startswith("b1:")
    assert "`do:`" in why and "`why:`" in why


def test_an_account_opening_with_his_act_stands():
    found = _found(INSTRUCTED, "b2 waits on operator: DO: listen to cuts/v2.mp4")
    assert found["refused"] == []


def test_only_an_operator_addressee_owes_the_form():
    """`external` and a routine slug are not read by him as a card, so their account is free."""
    found = _found("b1 waits on external: the vendor's reply to the 2 Dec quote",
                   "b2 waits on scheduler-builder: R3386 ships the submit button")
    assert found["refused"] == []


def test_a_goal_the_finish_does_not_owe_is_not_judged():
    found = accounting.problems(accounting.parse([NARRATED]), [GOALS[1]], [],
                                waits=accounting.waits([NARRATED]))
    assert found["refused"] == []


def test_the_run_is_told_once_and_the_instruction_is_what_lands(make_routine, scripted):
    """End to end: the narrated finish is set aside naming the form, the run restates it as
    an instruction, and that instruction is what the obligation carries to his card."""
    d = make_routine(slug="actr")
    atomic_write_json(d / obligations.FILE, {"open": [
        {"id": "b1", "text": GOALS[0]["text"], "quote": "show the image", "since": "2026-12-01",
         "from_run": "actr:1", "remains": ""}]})
    scripted([
        {"say": "Reading the recipe.", "kind": "read_file", "path": "main.md"},
        {**finish(), "accounting": [NARRATED]},
        {**finish(), "accounting": [INSTRUCTED]},
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts="20261203-200000")
    assert status == "ok"
    events, _ = read_events(run_dir / "transcript.jsonl")
    deferred = [e["payload"] for e in events if e["type"] == "observation"
                and e["payload"].get("accounting")]
    assert len(deferred) == 1 and deferred[0]["accounting"]["refused"][0].startswith("b1:")
    [row] = obligations.load(d)
    assert row["waits"] == "operator" and row["remains"].startswith("do: rebuild the engine")
