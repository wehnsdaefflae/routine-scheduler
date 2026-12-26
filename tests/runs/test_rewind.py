"""Where a transcript may be cut: which message opened a reply, what stays when that reply is
discarded, and the truncation that moves the rest aside."""

from __future__ import annotations

import json

import pytest

from conversation_events import RESUME_NOTE, obs, reply, said, turn, write_events
from rsched.engine.loop.history import replay_messages
from rsched.runs.rewind import cut_index_for_turn, reply_opening, rewind_transcript
from rsched.runs.transcript import read_events

REPLY1_TS = "2026-10-01T09:01:00+00:00"
REPLY2_TS = "2026-10-01T09:05:00+00:00"
HEADER = {"type": "header", "run_id": "c-flag:20261001-090000", "routine": "c-flag", "depth": 0}

#: The second reply is opened by "Make it angrier.", delivered after the resume note.
TWO_REPLIES = [
    HEADER,
    turn(1, path="state/plan.md"), obs(1),
    turn(2, "finish", status="ok", summary="Here is the first draft."),
    reply(2, REPLY1_TS, "Here is the first draft."),
    RESUME_NOTE,
    said("Make it angrier."),
    turn(3, "finish", status="ok", summary="I would rather not."),
    reply(3, REPLY2_TS, "I would rather not."),
]

#: A branch of a branch: the grandparent was forked at turn 1, in the middle of its reply; the
#: middle branch ran a complete reply and was forked at turn 4. Only the last reply is its own.
BRANCH_OF_A_BRANCH = [
    {**HEADER, "branched_from": {"slug": "c-mid", "turn": 4},
     "lineage": [{"slug": "c-grand", "turn": 1}, {"slug": "c-mid", "turn": 4}]},
    said("the grandparent's ask"), turn(1), obs(1),
    RESUME_NOTE, said("the middle branch's ask"),
    turn(2), obs(2), reply(2, REPLY1_TS, "mid replied"),
    RESUME_NOTE, said("the middle's second ask"),
    turn(4), obs(4),
    RESUME_NOTE, said("this branch's own ask"),
    turn(5, "finish", status="ok", summary="x"),
    reply(5, REPLY2_TS, "x")]


def _texts(opening: dict) -> list[str]:
    return [e["payload"]["text"] for e in opening["messages"]]


def test_a_reply_is_read_back_to_the_message_that_opened_it():
    """Everything through the previous reply's finish stays. The resume note goes with the
    message, or the next leg's boot would set a second one beside it."""
    opening = reply_opening(TWO_REPLIES, 3, REPLY2_TS)
    assert _texts(opening) == ["Make it angrier."] and not opening["first"]
    assert opening["keep"] == TWO_REPLIES.index(RESUME_NOTE)
    assert opening["served_by"] == "dummy/m"
    assert reply_opening(TWO_REPLIES, 3, "another ts") is None


def test_the_first_reply_is_cut_back_to_the_header():
    """No event carries the message it answers: that is the conversation's instruction."""
    opening = reply_opening(TWO_REPLIES, 2, REPLY1_TS)
    assert opening["first"] and opening["messages"] == [] and opening["keep"] == 1


def test_commands_before_the_message_stay_and_a_mid_reply_message_opened_nothing():
    """A slash command is an action, not prose, and a message injected mid-reply came after the
    reply began.
    """
    events = [*TWO_REPLIES[:6],
              said("/read_file notes.md", command=True),
              {"ts": "t", "type": "observation", "payload": {"kind": "read_file",
                                                            "user_command": True}},
              said("Summarise it."),
              turn(3), obs(3),
              said("and keep it short"),                         # injected mid-reply
              turn(4, "finish", status="ok", summary="x"),
              reply(4, REPLY2_TS, "x")]
    opening = reply_opening(events, 4, REPLY2_TS)
    assert _texts(opening) == ["Summarise it."]
    assert opening["keep"] == 8          # the slash command and its result are kept


def test_a_reply_that_ran_no_turn_is_told_apart_by_its_own_timestamp():
    """A refusal that exhausted the model chain finishes on the counter of the reply before it,
    and that is exactly the reply a person flags.
    """
    events = [*TWO_REPLIES[:6], said("Do it anyway."),
              {"ts": "t", "type": "error", "payload": {"where": "endpoint", "message": "x"}},
              reply(2, REPLY2_TS, "Endpoint failure: m refused the turn")]
    opening = reply_opening(events, 2, REPLY2_TS)
    assert _texts(opening) == ["Do it anyway."]
    assert opening["keep"] == 5 and opening["served_by"] == ""
    assert reply_opening(events, 2, REPLY1_TS)["first"] is True    # the earlier one


@pytest.mark.parametrize("header", [{}, {"lineage": [{"slug": "c-parent", "turn": 1}]}])
def test_a_branchs_own_reply_starts_after_the_history_it_inherited(header):
    """The copied history has no finish after it, so the fork turn is the bound, with or without
    a recorded lineage: the reply is opened by the branch's message, not the parent's."""
    events = [{**HEADER, "branched_from": {"slug": "c-parent", "turn": 1}, **header},
              said("parent's ask"), turn(1), obs(1),
              RESUME_NOTE, said("the branch's own ask"),
              turn(2, "finish", status="ok", summary="x"), reply(2, REPLY2_TS, "x")]
    opening = reply_opening(events, 2, REPLY2_TS)
    assert _texts(opening) == ["the branch's own ask"]
    assert opening["keep"] == 4 and not opening["first"]


@pytest.mark.parametrize(("turns", "ts", "opened_by", "keep"), [
    (2, REPLY1_TS, "the middle branch's ask", 4),
    (5, REPLY2_TS, "this branch's own ask", 13),
])
def test_every_fork_in_the_lineage_bounds_a_reply(turns, ts, opened_by, keep):
    """A branch of a branch inherits every cut: with the immediate fork alone, an inherited reply
    before it finds no bound and reads as the conversation's first."""
    opening = reply_opening(BRANCH_OF_A_BRANCH, turns, ts)
    assert opening["first"] is False
    assert _texts(opening) == [opened_by] and opening["keep"] == keep


def test_a_reply_no_message_opened_has_no_cut():
    """A leg resumed without a message has nothing to re-send."""
    events = [*TWO_REPLIES[:6], turn(3), obs(3),
              turn(4, "finish", status="ok", summary="carried on"), reply(4, REPLY2_TS, "x")]
    assert reply_opening(events, 4, REPLY2_TS)["keep"] is None


def test_the_cut_before_a_reply_moves_the_rest_aside(tmp_path):
    """Nothing is destroyed. result.md goes back to the last reply kept, because the next leg's
    digest reads it as the last result."""
    transcript = write_events(tmp_path, TWO_REPLIES)
    (tmp_path / "result.md").write_text("I would rather not.\n", encoding="utf-8")
    info = rewind_transcript(tmp_path, before_reply=(3, REPLY2_TS))
    assert info["kept_through_turn"] == 2 and info["dropped_events"] == 4
    assert read_events(transcript)[0] == TWO_REPLIES[:5]
    archived = (tmp_path / info["archive"]).read_text(encoding="utf-8")
    assert [json.loads(line) for line in archived.splitlines()] == TWO_REPLIES[5:]
    assert (tmp_path / "result.md").read_text(encoding="utf-8") == "Here is the first draft.\n"
    assert rewind_transcript(tmp_path, before_reply=(3, REPLY2_TS)) is None
    assert rewind_transcript(tmp_path, before_reply=(2, REPLY1_TS)) is not None
    assert not (tmp_path / "result.md").exists()           # no reply is left at all


def test_a_cut_through_a_turn_of_several_actions_keeps_all_of_them(tmp_path):
    """"Through turn N" is through the LAST action of turn N: after the first, the transcript would
    lack changes the run had already made."""
    events = [HEADER, turn(1, path="a"), obs(1), turn(1, path="b"), obs(1), turn(1, path="c"),
              obs(1), turn(2, "finish", status="ok"), reply(2, REPLY1_TS, "done")]
    transcript = write_events(tmp_path, events)
    assert cut_index_for_turn(events, 1) == 6
    assert rewind_transcript(tmp_path, keep_through_turn=1)["kept_through_turn"] == 1
    kept = read_events(transcript)[0]
    assert kept == events[:7]
    assert [m["role"] for m in replay_messages(kept)[0]] == ["assistant", "user"] * 3
