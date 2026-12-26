"""Reviewer feedback to the self-audit routine: every answered decision keeps its marker, and one
answer is one message however often it is sent."""

from __future__ import annotations

import pytest

from rsched.core.paths import read_json
from rsched.messages.audit_feedback import Feedback, write_feedback
from run_builders import hammer


def _queued(routine_dir) -> int:
    return len(list((routine_dir / "inbox").glob("msg-*.json")))


def test_answers_given_at_once_keep_every_marker(tmp_path):
    """They arrive on worker threads, and two unlocked rewrites of the marker file keep one of
    them: the other decision would present itself as open again."""
    def answer(tag: int) -> None:
        for i in range(30):
            write_feedback(tmp_path, Feedback(kind="decision", target=f"D{tag}{i:03d}",
                                              choice="yes"))

    assert hammer(answer) == []
    markers = read_json(tmp_path / "audit" / "decisions-answered.json")
    assert len(markers) == _queued(tmp_path) == 6 * 30


@pytest.mark.parametrize(("second", "messages"), [("leave it", 1), ("do both", 2)])
def test_a_repeated_answer_is_one_message_and_a_changed_mind_is_its_own(
        tmp_path, second, messages):
    """A double click must not make the next run read an answer twice. Keyed on the decision alone,
    the second thought would be lost."""
    first = write_feedback(tmp_path, Feedback(kind="decision", target="D2", choice="leave it"))
    again = write_feedback(tmp_path, Feedback(kind="decision", target="D2", choice=second))
    assert (first == again) is (messages == 1)
    assert _queued(tmp_path) == messages
