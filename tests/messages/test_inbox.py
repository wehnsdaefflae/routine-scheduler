"""A routine's inbox: what counts as waiting, what a drain hands a run, and what a leg that may not
consume a message is told about it."""

from __future__ import annotations

import pytest

from rsched.core.paths import atomic_write_json
from rsched.messages import inbox
from rsched.messages.audit_feedback import queued_messages
from rsched.messages.channels import LIVE_MESSAGE_VIAS
from rsched.messages.inbox import optional_freight
from rsched.readmodels.messages import _msg_row


@pytest.fixture
def d(tmp_path):
    """A routine directory with an empty inbox."""
    (tmp_path / "r" / "inbox").mkdir(parents=True)
    return tmp_path / "r"


def test_a_name_makes_a_message_replaceable_and_the_default_never_collides(d):
    """A report delivery reads its own message back by name to retract or replace it. Two unnamed
    messages can land within the same second of the clock that stamps them."""
    first = inbox.file_message(d, "hello", via="report", name="rep-R7")
    assert first.name == "msg-rep-R7.json"
    assert inbox.file_message(d, "hello again", via="report", name="rep-R7") == first
    assert [row["text"] for _, row in inbox.queued(d)] == ["hello again"]
    assert inbox.file_message(d, "one", via="web") != inbox.file_message(d, "two", via="web")


def test_a_half_written_message_is_neither_drained_nor_counted(d, tmp_path):
    """An atomic write's temp file stands in the inbox until its rename. A drain that took it
    would leave the writer nothing to rename, and lose the message.
    """
    inbox.file_message(d, "a real message", via="web")
    (d / "inbox" / ".msg-2026-09-22T120000.json.ab12.tmp").write_text("{partial",
                                                                      encoding="utf-8")
    drained = inbox.drain_messages(d, tmp_path / "consumed")
    assert [m["text"] for m in drained] == ["a real message"]
    assert (d / "inbox" / ".msg-2026-09-22T120000.json.ab12.tmp").exists()
    assert not inbox.has_pending_messages(d)


def test_an_unreadable_file_counts_as_work_only_for_the_run_gate(d):
    """To the gate a spurious run costs a run and a missed one is silence. A live run waiting
    on something its drain never delivers would wait forever.
    """
    (d / "inbox" / "msg-corrupt.json").write_text("{not json", encoding="utf-8")
    assert not inbox.has_pending_messages(d)
    assert inbox.has_pending_messages(d, on_unparseable=True)


def test_a_report_that_only_closes_a_thread_is_waiting_but_is_no_work(d):
    """A run bought by a closure would answer with another one."""
    inbox.file_message(d, "R9 closed: nothing left to do", via="report", name="rep-R9",
                       extra={"report": "R9", "from": "sibling", "closes": True})
    assert inbox.has_pending_messages(d)
    assert not inbox.has_pending_messages(d, include_closures=False)
    inbox.file_message(d, "R10: please look at this", via="report", name="rep-R10",
                       extra={"report": "R10", "from": "sibling"})
    assert inbox.has_pending_messages(d, include_closures=False)


def test_an_answer_is_never_counted_as_a_message(d):
    """It has its own matching pass, and must not buy a run."""
    (d / "inbox" / "answer-q-1.json").write_text('{"qid": "q-1", "text": "yes"}',
                                                 encoding="utf-8")
    assert not inbox.has_pending_messages(d)
    assert not inbox.has_pending_messages(d, on_unparseable=True)


def test_a_leg_that_may_not_consume_its_freight_is_told_what_is_waiting(d, tmp_path):
    """A resumed leg takes only what is addressed to a live run. Told nothing of the rest, it
    reads an answered decision as still open. It gets the first line, enough to recognise and
    not to act on, and consumes nothing.
    """
    inbox.file_message(d, "[AUDIT decision · D141] selected: option B\nand a second line",
                       via="web-audit", extra={"kind": "decision", "target": "D141"})
    inbox.file_message(d, "R18 from sibling: the util needs a flag", via="report",
                       name="rep-R18", extra={"report": "R18", "from": "sibling"})
    inbox.file_message(d, "talking to THIS run", via="web")

    freight = inbox.queued_freight(d, exclude_vias=LIVE_MESSAGE_VIAS)
    assert [f["via"] for f in freight] == ["web-audit", "report"]
    assert freight[0]["text"] == "[AUDIT decision · D141] selected: option B"
    assert freight[1]["report"] == "R18" and freight[1]["from"] == "sibling"
    assert len(inbox.drain_messages(d, tmp_path / "consumed")) == 3
    assert inbox.queued_freight(d, exclude_vias=LIVE_MESSAGE_VIAS) == []


def test_a_message_with_no_first_line_is_named_not_fatal(d):
    """Every scanner reads a whitespace-only text as a message, so what waits is said of it too."""
    inbox.file_message(d, "  \n ", via="web-audit")
    freight = inbox.queued_freight(d, exclude_vias=LIVE_MESSAGE_VIAS)
    assert [(f["via"], f["text"]) for f in freight] == [("web-audit", "")]


def test_the_drain_keeps_who_spoke(d, tmp_path):
    """`source` names the writer on a channel several share, such as which oversight rung
    directed the run.
    """
    inbox.file_message(d, "stay on the task", via="oversight", source="rung-2")
    inbox.file_message(d, "hello", via="web")
    drained = inbox.drain_messages(d, tmp_path / "consumed", vias=LIVE_MESSAGE_VIAS)
    assert {m["text"]: m.get("source") for m in drained} == {"stay on the task": "rung-2",
                                                             "hello": None}


@pytest.mark.parametrize(("record", "carried"), [
    ({"attachments": ["a/b.png"], "report": "R1"}, {"attachments": ["a/b.png"], "report": "R1"}),
    ({}, {}),
    ({"attachments": [], "report": ""}, {}),
    ({"report": 17}, {"report": "17"}),
    *(({"attachments": bad}, {}) for bad in ("a/b.png", {"path": "a/b.png"}, 7, True, None)),
])
def test_an_optional_key_is_carried_well_formed_or_not_at_all(record, carried):
    """A reader tests presence, so an empty value would be a second way to say nothing. A string of
    attachments, iterated, is one row per character."""
    assert optional_freight({"text": "x", **record}) == carried


def test_both_pages_read_a_malformed_message_alike(d):
    """The routine's own panel and the Messages page show the same file: a value one of them
    dropped and the other raised on would take that page down."""
    path = d / "inbox" / "msg-20260101-000000-bad.json"
    atomic_write_json(path, {"text": "a message", "ts": "2026-01-01T00:00:00+00:00",
                             "attachments": "not-a-list", "report": 17})
    (listed,) = queued_messages(d)
    for row in (listed, _msg_row(path, folder="inbox", editable=True)):
        assert "attachments" not in row and row["report"] == "17"
