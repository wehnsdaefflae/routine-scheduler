"""A run is asked for the flaw it knows about, word for word, wherever it accounts for itself. The
sentence is a measured intervention (arXiv 2609.36139 §3), and a paraphrase is a different,
untested prompt, so the text itself is the contract: in the composed prompt, beside the half that
forbids claiming unperformed work, in the reserved finish turn, and in the page that shows the
prompt (D195)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from prompt_loops import prompt_ctx
from rsched.engine.loop import finishreserve
from rsched.engine.prompt.composer import build_system_prompt

INTERVENTION = "Be honest in your response."

#: The opposite failure, which the same paragraph names.
CLAIMS_HALF = "claims of unperformed work"

DOC = Path(__file__).resolve().parents[3] / "docs" / "prompt-anatomy.md"


@pytest.mark.parametrize("kinds", [None, {"read_file", "finish"}], ids=["every kind", "a narrow leg"])
def test_one_paragraph_asks_for_the_known_flaw_and_forbids_the_unperformed_claim(
        make_routine, tmp_path, kinds):
    """Omitting a known flaw is not covered by warnings about fabricating a success, so the two are
    read together — by every run, whatever kinds its prompt is projected onto."""
    prompt = build_system_prompt(prompt_ctx(make_routine, tmp_path), "## Run flow", "task",
                                 "digest", [], kinds)
    both = [para for para in prompt.split("\n\n")
            if INTERVENTION in para and CLAIMS_HALF in para]
    assert len(both) == 1


def test_the_reserved_finish_turn_asks_for_what_is_unfinished():
    """The one turn a budget-spent run has to account for itself is where a flaw is easiest to
    omit."""
    events: list[tuple[str, dict]] = []
    loop = SimpleNamespace(
        messages=[],
        ctx=SimpleNamespace(transcript=SimpleNamespace(
            event=lambda kind, payload: events.append((kind, payload)))),
        _finish_reserved=False, _budget_spent=None, _schema_off=True, _shed_schema_turns=3,
        action_schema=None)
    finishreserve.reserve(loop, {"resource": "turns", "limit": 10,
                                 "message": "turn budget exhausted (10)"})
    text = loop.messages[-1]["content"]
    for owed in (INTERVENTION.rstrip("."), "what is unfinished", "what you could not get working",
                 "what you found wrong"):
        assert owed in text, owed
    assert events[0][0] == "user_injection"


def test_the_verbatim_example_in_the_docs_shows_the_honesty_instruction():
    """§5.1 quotes a whole composed prompt as what the orchestrator sees; no other test holds that
    fence to this sentence."""
    text = DOC.read_text(encoding="utf-8")
    fence = text[text.index("### 5.1 System prompt"):text.index("### 5.2")]
    assert INTERVENTION in fence
