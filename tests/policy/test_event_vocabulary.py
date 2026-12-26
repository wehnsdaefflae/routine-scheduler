"""The transcript's event types are a closed vocabulary, held where an event is written."""

import pytest

from rsched.runs.transcript import EVENT_TYPES, Transcript, read_events


def test_an_event_outside_the_vocabulary_is_refused_and_leaves_no_line(tmp_path):
    """Both readers, the console's renderer and the meta routines, take an unknown type for
    corruption, so the one writer refuses it before anything reaches the file.
    """
    path = tmp_path / "transcript.jsonl"
    transcript = Transcript(path)
    transcript.event("header", {})
    with pytest.raises(AssertionError, match="oversight_invented"):
        transcript.event("oversight_invented", {})
    transcript.close()
    assert [ev["type"] for ev in read_events(path)[0]] == ["header"]


def test_the_vocabulary_names_each_type_once():
    """A count of the tuple (the docs state one) is a count of the types."""
    assert len(set(EVENT_TYPES)) == len(EVENT_TYPES)
