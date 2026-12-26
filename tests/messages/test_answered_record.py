"""An answered decision outlives the run that consumes it: the pair stays readable in the archive, an
amendment reaches the next run, and one question keeps one row."""

from __future__ import annotations

import pytest

from rsched.messages import answerfile, questions

QID = "q-1"
ASK = "Which one?"


@pytest.fixture
def d(tmp_path):
    """A routine that asked one question."""
    questions.file_question(tmp_path, QID, ASK, ["a", "b"], "20260921-113706")
    return tmp_path


def _answer(routine_dir, text: str) -> None:
    answerfile.write(routine_dir, QID, {"text": text, "source": "web"})


def _next_run_reads(routine_dir) -> list[dict]:
    """The answers a run's boot is handed."""
    return questions.collect_deferred_answers(routine_dir, routine_dir / "consumed")


def test_a_consumed_answer_stays_readable_and_is_delivered_once(d):
    """The person who answered can still read what they said, and when a run took it. Keeping the
    record does not hand it to the next run again."""
    _answer(d, "it works now")
    assert [(p["qid"], p["answer"]) for p in _next_run_reads(d)] == [(QID, "it works now")]
    (row,) = questions.answered_questions(d)
    assert (row["qid"], row["question"], row["answer"]) == (QID, ASK, "it works now")
    assert row["answered"] is True and row["answer_source"] == "web" and row["consumed"]
    assert _next_run_reads(d) == [] and questions.open_questions(d) == []
    assert len(questions.answered_questions(d)) == 1


@pytest.mark.parametrize("amend", [
    lambda d, text: questions.revise_answer(d, QID, text), _answer], ids=["revised", "answered"])
def test_a_second_word_on_a_consumed_answer_reaches_the_next_run(d, amend):
    """A correction no run reads is not a correction. The ask comes back from the archive with it,
    and the archive keeps ONE row: the latest words, with the time the first ones were taken."""
    _answer(d, "a")
    first = _next_run_reads(d)
    assert "revised" not in first[0]
    amend(d, "a, and copy the credentials")
    (pair,) = _next_run_reads(d)
    assert (pair["question"], pair["answer"]) == (ASK, "a, and copy the credentials")
    assert not answerfile.path(d, QID).exists()
    (row,) = questions.answered_questions(d)
    assert row["answer"] == "a, and copy the credentials"
    assert row["revised"] is True and row["first_consumed"]


def test_a_revision_through_its_own_control_is_marked_as_one(d):
    _answer(d, "a")
    _next_run_reads(d)
    questions.revise_answer(d, QID, "b")
    assert _next_run_reads(d)[0]["revised"] is True


def test_an_answer_still_waiting_is_revised_in_place(d):
    """The next run reads one answer, not two."""
    _answer(d, "first")
    questions.revise_answer(d, QID, "second")
    assert [p["answer"] for p in _next_run_reads(d)] == ["second"]


def test_an_answer_nobody_gave_cannot_be_revised(d):
    """Inventing one would put words in a person's mouth."""
    with pytest.raises(LookupError, match="no answer on record"):
        questions.revise_answer(d, QID, "text")


def test_an_answer_to_no_question_on_record_is_left_alone(tmp_path):
    """It belongs to a run that is parked waiting for it, whose ask is held in its own status:
    consumed here, that run would wait on."""
    _answer(tmp_path, "yes")
    assert _next_run_reads(tmp_path) == []
    assert answerfile.path(tmp_path, QID).exists()
