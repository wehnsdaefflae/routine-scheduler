"""A resumed leg rebuilds the conversation from the transcript: the messages the live leg sent, in
their places, each thing said once — and the usage of every leg before it. A replay that differs
from the live prompt is written to the provider again instead of being read from its cache."""

from __future__ import annotations

from rsched.engine.loop.feeds import child_finished_message
from rsched.engine.loop.history import prior_usage, replay_messages


def _action(turn: int, **payload) -> dict:
    return {"type": "assistant_action", "turn": turn, "payload": {"say": "s", **payload}}


def _observation(turn: int, **payload) -> dict:
    return {"type": "observation", "turn": turn, "payload": payload}


def _finish(turn: int) -> dict:
    return _action(turn, kind="finish", status="ok", summary="done")


def test_the_conversation_is_rebuilt_in_the_order_it_was_held():
    """Actions, observations and injections become messages; bookkeeping events add none."""
    msgs, last_turn, records = replay_messages([
        {"type": "header", "run_id": "r:1"},
        _action(1, kind="write_file", path="a.txt"),
        _observation(1, kind="write_file", path="a.txt", bytes=3),
        {"type": "user_injection", "payload": {"text": "hi there"}},
        {"type": "compaction", "payload": {"elided_messages": 5}},
        _finish(2),
        {"type": "finish", "payload": {"status": "partial"}},
    ])
    assert last_turn == 2 and [r["turn"] for r in records] == [1, 2]
    assert [m["role"] for m in msgs] == ["assistant", "user", "user", "assistant"]
    for message, part in zip(msgs, ("a.txt", "wrote 3 bytes", "hi there", "finish"), strict=True):
        assert part in message["content"]


def test_a_child_s_announcement_is_rebuilt_as_it_was_said_where_it_was_said():
    """It is a live append with no event of its own, so it comes back from `child_end`, naming the
    files that were handed back, between the turns it arrived between."""
    ended = {"n": 1, "label": "t1", "workflow": "general-task", "mode": "sequential",
             "status": "ok", "summary": "CHILD-RESULT", "turns": 4}
    collected = ["artifacts/from-sub-1/report.md"]
    msgs, _, _ = replay_messages([
        _action(1, kind="child", mode="sequential", prompt="p", label="t1"),
        _observation(1, kind="child", mode="sequential", n=1, label="t1", started=True),
        {"type": "child_end", "payload": {**ended, "collected": collected}},
        _finish(2),
    ])
    live = child_finished_message(**ended, collected=tuple(collected))
    assert [m["content"] == live for m in msgs] == [False, False, True, False]
    assert collected[0] in live


def test_a_child_that_ended_as_the_run_was_killed_is_still_announced():
    """No turn followed its end, so nothing later in the transcript would carry the result."""
    ended = {"n": 1, "label": "t1", "workflow": "general-task", "mode": "parallel",
             "status": "ok", "summary": "CHILD-RESULT", "turns": 3}
    msgs, _, _ = replay_messages([{"type": "child_end", "payload": ended}])
    assert [m["content"] for m in msgs] == [child_finished_message(**ended, collected=())]


def test_a_result_a_wait_already_delivered_is_not_announced_again():
    """The summary is inside the `wait` observation; announcing it too would say it twice."""
    ended = {"n": 1, "label": "t1", "mode": "sequential", "status": "ok",
             "summary": "WAITED-RESULT", "turns": 4}
    msgs, _, _ = replay_messages([
        _action(1, kind="wait", n=1),
        {"type": "child_end", "payload": {**ended, "workflow": "general-task"}},
        _observation(1, kind="wait", timed_out=False, still_running=[], finished=[ended]),
        _finish(2),
    ])
    assert "\n".join(m["content"] for m in msgs).count("WAITED-RESULT") == 1


def test_a_blocking_answer_is_said_once():
    """The answer is in the `ask_user` observation; its own event is the record, not a message."""
    msgs, _, _ = replay_messages([
        _action(1, kind="ask_user", question="Go?", mode="blocking"),
        {"type": "question", "payload": {"qid": "q1", "question": "Go?", "mode": "blocking"}},
        {"type": "answer", "payload": {"qid": "q1", "text": "UNIQUE-ANSWER", "source": "web"}},
        _observation(1, kind="ask_user", qid="q1", mode="blocking", answered=True,
                     answer="UNIQUE-ANSWER", source="web"),
    ])
    assert "\n".join(m["content"] for m in msgs).count("UNIQUE-ANSWER") == 1


def test_the_usage_of_every_earlier_leg_is_counted():
    """Actions, subcalls and compactions alike, so status.json shows the run's true total."""
    assert prior_usage([
        {"type": "assistant_action", "usage": {"in": 100, "out": 10, "cached_in": 50}},
        _observation(1, kind="llm", usage={"in": 20, "out": 5, "cost": 0.01}),
        _observation(1, kind="write_file", bytes=3),
        {"type": "compaction", "payload": {"usage": {"in": 200, "out": 40}}},
        {"type": "finish", "payload": {"status": "partial"}},
        {"type": "assistant_action", "usage": {"in": 30, "out": 3, "cache_write": 7}},
    ]) == {"in": 350, "out": 58, "cached_in": 50, "cache_write": 7, "cost": 0.01}
