"""An answer reaches the run that asked through two doors, the digest it boots with and the message a
live one is handed, and both say the same things about it."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from decision_builders import pending_question
from helpers import run_context
from rsched.engine.loop import feeds
from rsched.engine.prompt.digest import state_digest
from rsched.messages import answerfile, decline, patchreceipt, proofs, questions
from rsched.runs.transcript import read_events

QID = "q-20261021-013505-40"
PROOF = {"yes": {"predicate": "release_names_item", "reads": "state/shipped.jsonl",
                 "category": "routine_act"}}


def _boot_digest(routine_dir) -> str:
    return state_digest(routine_dir, questions.collect_deferred_answers(
        routine_dir, routine_dir / "consumed"), [])


def _live_loop(routine_dir):
    loop = SimpleNamespace(ctx=run_context(routine_dir, "20261021-013505"), messages=[],
                           consumed_dir=routine_dir / "consumed", resume=False,
                           executed_actions=1, freight_named=set(),
                           children=SimpleNamespace(children={}))
    feeds.drain_injections(loop)
    return loop


def _live_message(routine_dir) -> str:
    (message,) = _live_loop(routine_dir).messages
    return message["content"]


@pytest.mark.parametrize("door", [_boot_digest, _live_message])
@pytest.mark.parametrize(("asked", "answer", "verdict"), [
    ({"config_patch": {"budgets": {"max_turns": 600}}}, {"text": "yes", patchreceipt.APPLIED: False},
     "config_patch NOT APPLIED"),
    ({}, decline.payload(QID, "too dear"), "The operator's reason: too dear"),
    ({"options": ["yes"], "proof": proofs.filed(PROOF)}, {"text": "yes"},
     "`release_names_item` over state/shipped.jsonl"),
], ids=["a settings change", "a refusal", "a proof"])
def test_both_doors_carry_every_verdict_an_answer_has(make_routine, door, asked, answer, verdict):
    """One that reached the booting run alone would leave a run that asked and stayed alive to
    guess what the bare words mean."""
    d = make_routine(slug="r")
    pending_question(d, QID, **asked)
    answerfile.write(d, QID, answer)
    text = door(d)
    assert answer["text"] in text and verdict in text


REL = "attachments/20261230-120000-crop.png"


@pytest.mark.parametrize("door", [_boot_digest, _live_message])
def test_both_doors_name_the_file_an_answer_came_with(make_routine, door):
    """An answer may BE a photograph of the thing asked about. The path is what the run acts on,
    so a door that only carried the words would leave the file invisible to it."""
    d = make_routine(slug="r")
    (d / "attachments").mkdir(exist_ok=True)
    (d / REL).write_bytes(b"\x89PNG\r\n\x1a\n")
    pending_question(d, QID)
    answerfile.write(d, QID, {"text": "the left one", "attachments": [REL]})
    assert REL in door(d)


def test_a_live_runs_injection_carries_the_answers_file_for_the_renderer(make_routine):
    """The mid-run door hands the files on the message itself, as a user message's are handed:
    the engine turns them into sight and the chat renders the row."""
    d = make_routine(slug="r")
    (d / "attachments").mkdir(exist_ok=True)
    (d / REL).write_bytes(b"\x89PNG\r\n\x1a\n")
    pending_question(d, QID)
    answerfile.write(d, QID, {"text": "the left one", "attachments": [REL]})
    loop = _live_loop(d)
    written, _offset = read_events(loop.ctx.run_dir / "transcript.jsonl")
    events = [e for e in written if e["type"] == "user_injection"]
    assert [e["payload"].get("attachments") for e in events] == [[REL]]
