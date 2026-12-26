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

QID = "q-20261021-013505-40"
PROOF = {"yes": {"predicate": "release_names_item", "reads": "state/shipped.jsonl",
                 "category": "routine_act"}}


def _boot_digest(routine_dir) -> str:
    return state_digest(routine_dir, questions.collect_deferred_answers(
        routine_dir, routine_dir / "consumed"), [])


def _live_message(routine_dir) -> str:
    loop = SimpleNamespace(ctx=run_context(routine_dir, "20261021-013505"), messages=[],
                           consumed_dir=routine_dir / "consumed", resume=False,
                           executed_actions=1, freight_named=set(),
                           children=SimpleNamespace(children={}))
    feeds.drain_injections(loop)
    (message,) = loop.messages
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
