"""A background call that ends with no result, abandoned at the run's end or cancelled by the run,
is worded as a sentence that says what was lost. A call that started, and one that landed, keep
their own words."""

from __future__ import annotations

import pytest

from rsched.engine.observations import render

#: Exactly the keys `background.settle` writes for a call still running at run end.
ABANDONED = {
    "kind": "script", "background": True, "handle": "bg1", "started_turn": 544,
    "abandoned": True, "llm_calls_abandoned": 0,
    "note": "the run ended before this background action finished; its result is lost "
            "and nothing in the run read it",
}

#: Exactly the keys `background.kill` writes for a cancelled call.
CANCELLED = {
    "kind": "util", "background": True, "handle": "bg2", "started_turn": 12,
    "cancelled": True, "had_landed": False, "stopped_work": True,
    "note": "the run cancelled this background call; its result was not delivered; "
            "its command's process group was terminated",
}


@pytest.mark.parametrize(("obs", "word"), [(ABANDONED, "ABANDONED"), (CANCELLED, "CANCELLED")],
                         ids=["abandoned", "cancelled"])
def test_a_background_end_with_no_result_renders_its_own_sentence(obs, word):
    """Neither payload carries the kind's own fields, so its renderer has nothing to read."""
    text, defect = render.render_observation(obs)
    assert defect is None
    assert word in text
    assert obs["handle"] in text
    assert str(obs["note"]) in text
    assert "{" not in text


def test_a_started_call_names_its_handle():
    """The real observation comes at a later boundary."""
    started = {"kind": "script", "background": True, "handle": "bg1", "started_turn": 3,
               "started": True, "note": "the real observation arrives at a later boundary"}
    text, defect = render.render_observation(started)
    assert defect is None
    assert "STARTED IN THE BACKGROUND as `bg1`" in text


def test_a_landed_background_result_still_renders_through_its_kind():
    """It carries its kind's fields, exit code and all."""
    landed = {"kind": "script", "name": "gridworld", "exit": 0, "stdout": "ok",
              "background": True, "handle": "bg1", "started_turn": 544}
    text, defect = render.render_observation(landed)
    assert defect is None
    assert "gridworld" in text and "exit 0" in text
