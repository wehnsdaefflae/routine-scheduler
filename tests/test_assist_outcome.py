"""The `outcome-questioned` assist predicate (engine/assists/predicates.py) — a person's words question
what the routine PRODUCES, so the `outcome-first` rule's line reaches the run at that moment.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.engine.assists import predicates
from rsched.engine.assists.state import AssistState

COMPLAINTS = ["do you even send out applications?",
              "work on your skills… you need to get better",
              "0 wins across 17 sends",
              "zero interviews so far",
              "keine Antworten bisher — bringt nichts"]
ORDINARY = ["please send the mail to Anna", "good work, thanks", "no need to ask me",
            "spend considerably more time on self-healing"]


@pytest.mark.parametrize("text", COMPLAINTS)
def test_the_operators_own_complaints_are_heard(text):
    assert predicates.questions_results(text)


@pytest.mark.parametrize("text", ORDINARY)
def test_an_ordinary_instruction_is_not(text):
    assert not predicates.questions_results(text)


def test_each_message_is_read_once_including_the_ones_boot_delivered(tmp_path, monkeypatch):
    texts = ["do you even send out applications?"]
    monkeypatch.setattr("rsched.engine.goals.goals.transcript_events", lambda run_dir: [])
    monkeypatch.setattr("rsched.engine.goals.personwords.person_texts",
                        lambda events, brief="": list(texts))
    ctx = SimpleNamespace(user_replies=1, run_dir=tmp_path, brief="")
    s = SimpleNamespace(ctx=ctx, loop=SimpleNamespace(assists=AssistState()))
    assert predicates.outcome_questioned(s)          # boot's message, at the first look
    assert not predicates.outcome_questioned(s)      # nobody spoke since: no reread
    ctx.user_replies, texts[:] = 2, [*texts, "thanks, carry on"]
    assert not predicates.outcome_questioned(s)      # the new words are ordinary
