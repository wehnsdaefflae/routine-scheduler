"""What a hold promises, in the two places it is said: the observation the run reads
(`engine/observations/holds.py`) and the transcript a person reads
(`static/components/transcript/obs-text.js`). Each layer spends only its own hold, so an action
released by one may still be held by the other. Neither surface may therefore promise that sending
the action again runs it."""

from __future__ import annotations

import re

import pytest

from rsched.engine.observations import holds
from tree_index import static_texts

CONSOLE_FILE = "components/transcript/obs-text.js"


def _console() -> dict[str, str]:
    """The console's sentence per layer, its string pieces joined as they render."""
    joined = re.sub(r'"\s*\+\s*"', "", static_texts(".js")[CONSOLE_FILE])
    sentences = re.findall(r'\\nEmitting (.*?)";', joined, re.DOTALL)
    assert len(sentences) == 2, "one sentence per layer; a third copy is a third to keep in step"
    return {"reminder" if "this caution" in s else "rule": s for s in sentences}


ENGINE = {"rule": holds._PROCEED, "reminder": holds._PROCEED_REMINDER}
#: What each layer's hold covers, in the words both surfaces use.
SCOPE = {"rule": "one hold per action string per run — per reply, in a conversation",
         "reminder": "holds every other or later action it matches"}


@pytest.mark.parametrize("layer", SCOPE)
def test_neither_surface_promises_that_the_action_runs_and_both_state_the_scope(layer):
    """A run promised a release and then held again reads the seam as ignoring its answer."""
    for said in (ENGINE[layer], _console()[layer]):
        assert "runs it" not in said.lower() and "runs this time" not in said.lower()
        assert "separate hold" in said.lower()
        assert SCOPE[layer] in said
