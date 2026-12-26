"""What comes DOWN from a supervisor: a verdict, a disposition and at most five lines. Anything
else is refused rather than coerced, since a repaired directive is authority nobody can audit, and
`continue` carries nothing at all."""

from __future__ import annotations

import pytest

from ladder_fakes import ladder_directive
from rsched.engine.oversight import directive

CONTINUE = {"verdict": "on_track", "disposition": "continue"}
REDIRECT = {"verdict": "drifting", "disposition": "redirect"}


def test_a_valid_directive_is_kept_as_it_came():
    """Every field survives, the five-line limit included."""
    given = ladder_directive(instruction=["a", "b", "c", "d", "e"])
    assert directive.validate_directive(given, cap=20) == given


@pytest.mark.parametrize("bad", [
    {"verdict": "vibes", "disposition": "continue"},
    {"verdict": "on_track", "disposition": "wander"},
    {"verdict": "on_track"},
    {"disposition": "continue"},
    REDIRECT | {"instruction": []},
    REDIRECT | {"instruction": ["a"] * 6},
    CONTINUE | {"next_rung_in": 0},
    CONTINUE | {"instruction": ["Keep going but also do this."]},
], ids=["unknown verdict", "unknown disposition", "no disposition", "no verdict",
        "a redirect with nothing to say", "six lines", "no turn until the next rung",
        "a continue that says something"])
def test_a_malformed_directive_is_refused(bad):
    with pytest.raises(ValueError):
        directive.validate_directive(bad, cap=20)


def test_the_next_interval_is_capped_at_the_operator_s():
    """Or a supervisor could switch itself off."""
    out = directive.validate_directive(CONTINUE | {"next_rung_in": 9999}, cap=15)
    assert out["next_rung_in"] == 15


def test_the_worker_reads_a_directive_only_when_it_says_something():
    """It names the rung, the verdict and the disposition, and every line of the instruction."""
    text = directive.render_directive(
        {"verdict": "stalled", "disposition": "narrow",
         "instruction": ["Drop the browser probe.", "Land the parser test."],
         "next_look": "Whether the parser test exists.", "next_rung_in": 8}, rung=1)
    for said in ("stalled", "narrow", "Drop the browser probe.", "Land the parser test."):
        assert said in text
    assert "rung 1" in text.lower()
    assert directive.render_directive(CONTINUE, rung=1) == ""
