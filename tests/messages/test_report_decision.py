"""A report whose question is the user's own: its options make a decision card, and the answer comes
back to the ledger and to the routine that owns the work."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from helpers import bare_routine
from report_fleet import FINDER, TRIAGE, ReportFleet
from rsched.core.paths import read_json, read_jsonl
from rsched.engine.actions.validate import validate_action
from rsched.engine.asks.grammar import ASK_OPTIONS_MAX
from rsched.engine.observations.render import format_observation
from rsched.messages import inbox
from rsched.messages.questions import open_questions
from rsched.messages.reports import answers, ledger
from rsched.messages.reports.ledger import reports_path

PICKS = ["enumerate them", "leave it as one root", "ask per routine"]


@pytest.fixture
def fleet(tmp_path):
    return ReportFleet(tmp_path)


def test_options_file_a_decision_beside_the_report(fleet):
    """The work still goes to its owner. The question waits with the routine that asked, where
    every page looks for one, and stands alone: the report's words, its id, who acts on it. The
    run is told, or it would ask the same thing again."""
    obs = fleet.report(FINDER, "enumerating own_dir's writable children", target=TRIAGE,
                       detail="It changes what every shell-holding routine can write.",
                       options=PICKS)
    assert (fleet.home / TRIAGE / "inbox" / "msg-rep-R1.json").is_file()
    qid = obs["decision_qid"]
    asker = fleet.home / FINDER
    assert [q["qid"] for q in open_questions(asker)] == [qid]
    record = read_json(asker / "questions" / "pending" / f"{qid}.json")
    assert (record["type"], record["mode"], record["options"]) == ("report", "deferred", PICKS)
    assert (record["report"], record["report_target"]) == ("R1", TRIAGE)
    assert all(said in record["question"] for said in ("enumerating own_dir", "R1", TRIAGE))
    loop = fleet.loop(FINDER)
    assert loop.ctx.asks_deferred == 1 and [kind for kind, _ in loop.events] == ["question"]
    told = format_observation(obs)
    assert "OPEN DECISION" in told and qid in told
    assert "YOUR inbox" in told and "do not also ask it as an ask_user" in told


@pytest.mark.parametrize("action", [{}, {"target": "no-such-routine", "options": ["a", "b"]}])
def test_a_plain_or_refused_report_asks_the_user_nothing(fleet, action):
    """A card per report would be a page of rows nobody owes an answer to, and one for a refused
    report would ask about work nobody has."""
    assert "decision_qid" not in fleet.report(FINDER, **action)
    assert open_questions(fleet.home / FINDER) == []
    assert fleet.loop(FINDER).ctx.asks_deferred == 0


def test_the_options_are_capped_as_an_asks_are():
    """A list too long to scan is a question to rephrase."""
    def problems(count: int) -> list[str]:
        return validate_action({"kind": "report", "say": "s", "title": "t",
                                "options": [f"o{i}" for i in range(count)]})

    assert problems(ASK_OPTIONS_MAX) == []
    assert any("at most" in p and "report" in p for p in problems(ASK_OPTIONS_MAX + 1))


# ---- the answer ------------------------------------------------------------------------------

def _answers(home) -> list[dict]:
    return [row for row in read_jsonl(reports_path(home)) if row.get("event") == "answered"]


@pytest.fixture
def relayed(tmp_path):
    """Answer the decision R9 raised for `owner`; returns what its inbox holds."""
    bare_routine(tmp_path, "owner")

    def relay(answer: str) -> list[dict]:
        answers.relay(SimpleNamespace(routines_home=tmp_path),
                      {"report": "R9", "report_target": "owner", "routine": "asker"}, answer)
        return [message for _path, message in inbox.queued(tmp_path / "owner")]
    return relay


def test_the_owner_of_the_work_is_told_and_the_ledger_says_who_must_act(tmp_path, relayed):
    (message,) = relayed("do (b)")
    assert "[decision on R9]" in message["text"] and "do (b)" in message["text"]
    (row,) = _answers(tmp_path)
    assert (row["id"], row["by"], row.get("to")) == ("R9", "do (b)", "owner")


def test_a_repeated_answer_tells_the_owner_once_and_a_correction_again(tmp_path, relayed):
    """The same card can be answered twice. The message's name only holds while it is queued: after
    a run has drained it, a repeat would deliver one decision a second time."""
    assert len(relayed("do (b)")) == 1
    assert len(inbox.drain_messages(tmp_path / "owner", tmp_path / "consumed")) == 1
    assert relayed("do (b)") == []
    assert len(relayed("do (c) instead")) == 1


def test_an_unreadable_ledger_still_relays_the_answer(relayed, monkeypatch):
    """Telling the owner twice is a cost; losing the decision is not survivable."""
    def unreadable(_path):
        raise OSError("unreadable")

    monkeypatch.setattr(answers, "read_jsonl", unreadable)
    assert len(relayed("do (b)")) == 1


def test_an_answer_does_not_end_the_reports_thread(fleet):
    """It decides the work, which nobody has done yet: triage still sees the row. With no owner to
    tell, the ledger is the answer's only reader."""
    fleet.report(FINDER)
    assert answers.record(fleet.home, "R1", "Both")
    assert [(row["id"], row["by"]) for row in _answers(fleet.home)] == [("R1", "Both")]
    assert fleet.status("R1") == ["open"]
    assert "answered" not in ledger.TERMINAL_EVENTS
    for event, disposition in (("answered", "open"), ("retracted", "settled")):
        assert ledger.event_hook(report_id="R1", event=event).disposition == disposition


def test_only_a_change_of_answer_is_a_new_fact(tmp_path):
    """Compared with the latest word alone, after collapsing whitespace: going back to an earlier
    one is a change too. An empty answer, or one to no report, is none."""
    said = ["do (a)", "do (a)", "  do   (a) ", "do (b)", "do (a)", "   "]
    assert [answers.record(tmp_path, "R1", text) for text in said] == [
        True, False, False, True, True, False]
    assert answers.record(tmp_path, "", "Both") is False
    assert [row["by"] for row in _answers(tmp_path)] == ["do (a)", "do (b)", "do (a)"]


def test_a_long_answer_is_one_short_row(tmp_path):
    """The whole answer lives in the question's own record; the ledger holds a handle to it."""
    answers.record(tmp_path, "R2", "x" * 900)
    answers.record(tmp_path, "R3", "first line\n\nsecond line")
    long, two_lines = _answers(tmp_path)
    assert len(long["by"]) == answers.ANSWER_MAX and two_lines["by"] == "first line second line"


def test_an_answer_naming_no_filed_report_is_no_report(tmp_path):
    """An event is a fact about a report. Folded into a row of its own, it would be listed as open
    work with no title, sender or owner."""
    assert answers.record(tmp_path, "R77", "Both")
    assert ledger.read_reports(reports_path(tmp_path)) == []
