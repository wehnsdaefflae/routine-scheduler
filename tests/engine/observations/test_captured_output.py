"""What a command printed is captured under a hard limit: an overflow becomes a parseable envelope
that says it is incomplete, which is another loss than an observation's shortened preview. A secret
the command was handed is REDACTED by name in the capture itself, since the observation, the
transcript and the spill file are all copies of it."""

from __future__ import annotations

import io
import json

import pytest

from rsched.engine.observations import outputs
from rsched.engine.observations.capture import command_output
from rsched.redaction.captured_output import read_capped
from util_output_ctx import output_ctx


@pytest.mark.parametrize("size", [999, 1000])
def test_under_limit_output_is_unchanged(size):
    """The limit itself is still inside."""
    text = "x" * size
    result = read_capped(io.StringIO(text), 1000)
    assert result == text
    assert not result.capture_truncated


@pytest.mark.parametrize("text", ["x" * 1001, json.dumps(["word"] * 1000),
                                  '\\"\n😀' * 1000],
                         ids=["plain-overflow", "json-array", "escapes-and-emoji"])
@pytest.mark.parametrize("diagnostic", ["", "process group killed after timeout"],
                         ids=["no-diagnostic", "killed-after-timeout"])
def test_overflow_envelope_is_parseable_and_serialized_size_bounded(text, diagnostic):
    """Whatever the text escapes to, and with the reason the capture ended when there is one."""
    result = read_capped(io.StringIO(text), 1000, diagnostic=diagnostic)
    value = json.loads(result)
    assert result.capture_truncated
    assert value["complete"] is False
    assert value["capture_truncated"] is True
    assert value["diagnostic"] == diagnostic
    assert text.startswith(value["preview"])
    assert len(result) <= 1000


def test_spill_does_not_claim_lost_original_is_complete(make_routine):
    """The pointer says the file holds an incomplete capture."""
    ctx = output_ctx(make_routine)
    result = read_capped(io.StringIO("x" * 30001), 30000)
    obs = command_output(ctx, "fixture", result, result, 0)
    assert obs["capture_truncated"] == {"stdout": True, "stderr": True}
    assert "compression" not in obs
    pointer = obs["full_output"]
    assert pointer["stdout_capture_truncated"]
    assert "incomplete capture envelope" in outputs.pointer_line(pointer)
    stored = (ctx.routine.dir / pointer["stdout"]).read_text()
    assert json.loads(stored)["complete"] is False


TOKEN = "ghp_SECRETVALUE0123456789"


def test_a_printed_secret_is_redacted_by_name():
    """The name stays, so the run can see what was withheld."""
    text = f"Authorization: Bearer {TOKEN}\nok\n"
    result = read_capped(io.StringIO(text), 1000, secrets={"GH_TOKEN": TOKEN, "PIN": "1234"})
    assert TOKEN not in result
    assert "[secret GH_TOKEN redacted]" in result and result.endswith("ok\n")
    assert not result.capture_truncated


def test_a_short_value_is_left_alone():
    """Below REDACT_MIN_CHARS a value is too likely to be ordinary output ("8080", "true")."""
    assert read_capped(io.StringIO("port 8080\n"), 1000, secrets={"PORT": "8080"}) == "port 8080\n"


@pytest.mark.parametrize("head", [1, 8, 60, 150, 200, 201, 202])
def test_a_secret_straddling_the_cap_leaves_no_prefix_in_the_preview(head):
    """The cut never splits a value: a secret crossing the capture limit is redacted whole,
    never kept as a head the reader can complete. The value is long, because the envelope cuts
    the preview again and would hide a short head by itself."""
    limit = 200
    key = "".join(f"<{n:03d}>" for n in range(80))
    text = "x" * (limit + 1 - head) + key + "y" * 500
    result = read_capped(io.StringIO(text), limit, secrets={"KEY": key})
    preview = json.loads(result)["preview"]
    assert result.capture_truncated
    assert "<" not in preview
