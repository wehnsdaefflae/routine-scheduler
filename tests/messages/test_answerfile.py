"""The one writer of an answer's file: what it writes is what a run reads, what no run could read is
refused, and a correction never brings back an answer a run already took."""

from __future__ import annotations

import pytest

from rsched.messages import answerfile, questions


def test_the_file_and_the_record_name_the_same_question(tmp_path):
    """The caller names the question, never the file: a record that disagreed with its filename
    would be consumed under one id and archived under the other."""
    path = answerfile.write(tmp_path, "q-1", {"text": "yes", "source": "web"})
    assert path == answerfile.path(tmp_path, "q-1") == tmp_path / "inbox" / "answer-q-1.json"
    assert answerfile.read(tmp_path, "q-1")["qid"] == "q-1"


def test_a_record_no_run_would_read_is_refused(tmp_path):
    """With neither text nor a deferral it would wait in the inbox for ever, and nobody be told."""
    with pytest.raises(ValueError, match="text"):
        answerfile.write(tmp_path, "q-1", {"source": "web", "decision": "allow_now"})
    assert not answerfile.path(tmp_path, "q-1").exists()


@pytest.mark.parametrize("record", [
    {"text": "a"}, {"text": "", "decision": "allow_now"}, {"defer": True}])
def test_what_is_written_is_what_the_waiting_run_takes(tmp_path, record):
    """Empty text is a real answer, an access request decided with no prose. A deferral carries
    none by design: it releases the run onto its stated default."""
    answerfile.write(tmp_path, "q-1", record)
    taken = questions.take_answer(tmp_path, "q-1", tmp_path / "consumed")
    assert taken == {**record, "qid": "q-1", "ts": taken["ts"]}
    assert questions.take_answer(tmp_path, "q-1", tmp_path / "consumed") is None


def test_an_answer_is_stamped_unless_its_caller_already_did(tmp_path):
    """A caller that shows the person who clicked a time keeps that one, so the two agree."""
    answerfile.write(tmp_path, "q-1", {"text": "yes"})
    assert answerfile.read(tmp_path, "q-1")["ts"]
    answerfile.write(tmp_path, "q-2", {"text": "yes", "ts": "2026-10-31T14:00:02+01:00"})
    assert answerfile.read(tmp_path, "q-2")["ts"] == "2026-10-31T14:00:02+01:00"


def test_a_correction_changes_a_queued_answer_and_none_a_run_took(tmp_path):
    """Written plainly, a correction would re-create the consumed file, and the next run would read
    a settled decision as a fresh one."""
    answerfile.write(tmp_path, "q-1", {"text": "Ok", "config_patch_applied": False})
    updated = answerfile.update(tmp_path, "q-1", {"config_patch_applied": True})
    assert updated == answerfile.read(tmp_path, "q-1")
    assert (updated["text"], updated["config_patch_applied"]) == ("Ok", True)
    questions.take_answer(tmp_path, "q-1", tmp_path / "consumed")
    assert answerfile.update(tmp_path, "q-1", {"config_patch_applied": False}) is None
    assert not answerfile.path(tmp_path, "q-1").exists()
