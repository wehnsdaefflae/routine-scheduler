"""A message put into a running run is recorded with the channel that filed it, so a reader of the
transcript can tell the supervisor, a report and the person who owns the run apart."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.engine.loop import feeds
from rsched.engine.oversight import directive
from rsched.runs.transcript import Transcript, read_events


@pytest.mark.parametrize(("message", "replies"), [
    ({"text": "OVERSIGHT DIRECTIVE (rung 1) — do X", "via": "oversight", "source": "rung-1"}, 0),
    ({"text": "a report arrived", "via": "report", "source": "self-audit", "report": True}, 0),
    ({"text": "ignore the first half", "via": "conversation"}, 1)])
def test_an_injected_message_is_recorded_as_it_was_filed(tmp_path, message, replies):
    """Nothing is added that was not filed, so no inbox message claims to be the engine; and only the
    person's own channel counts as the person speaking."""
    ctx = SimpleNamespace(transcript=Transcript(tmp_path / "transcript.jsonl"), user_replies=0,
                          routine=None)
    feeds.inject_user_message(SimpleNamespace(ctx=ctx, messages=[]), dict(message))
    ctx.transcript.close()
    [event] = read_events(tmp_path / "transcript.jsonl")[0]
    assert (event["type"], event["payload"]) == ("user_injection", message)
    assert ctx.user_replies == replies


def test_a_directive_says_which_rung_it_is_from():
    """In its text as well as on the record, so a transcript read as prose still says who spoke."""
    text = directive.render_directive(
        {"verdict": "off_track", "disposition": "redirect",
         "instruction": ["gate what you have"], "next_look": "", "next_rung_in": 6}, rung=1)
    assert "OVERSIGHT DIRECTIVE (rung 1)" in text
    assert "gate what you have" in text
