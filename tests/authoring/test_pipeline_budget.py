"""The materialization pipeline's OUTPUT BUDGET (`authoring/decompose.py`): what each call asks
for, against what the model can actually return.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.authoring import decompose
from rsched.config import DEFAULT_MODEL_MAX_TOKENS
from rsched.endpoints.base import Completion

OUTLINE = {"stages": [{"name": "work", "scope": "do it", "inputs": "-", "outputs": "-"}]}
MAIN = {"main": "## Run flow\n\n1. **work** — `stages/work.md`\n\n## Done when\n\n- d1 — it ran\n"}
STAGE = {"body": "Read the inbox.\nWrite the record."}
CONSTANTS = [decompose.OUTLINE_MAX_TOKENS, decompose.MAIN_MAX_TOKENS, decompose.STAGE_MAX_TOKENS]


def _asked(**ref_fields) -> list[int]:
    """Drive the whole pipeline (outline → main → one stage) with a scripted model, and return
    the `max_tokens` each of the three calls ASKED for, in order.
    """
    answers = iter([OUTLINE, MAIN, STAGE])
    asked: list[int] = []

    def complete(_messages, **kw):
        asked.append(kw["max_tokens"])
        # A REAL Completion, never a namespace standing in for one: `generate_recipe` reads whatever
        # fields an endpoint fills, and a hand-built surface lacks the next one added (F766).
        return Completion(parsed=next(answers), text="")

    ref = SimpleNamespace(model="m", effort="", temperature=None, **ref_fields)
    _, stages = decompose.generate_recipe(lambda: (SimpleNamespace(complete=complete), ref), "raw",
                                          "task", pins=[], done_when=[], never=[], slug="general-task")
    assert stages["work"]      # the pipeline really ran, it did not degrade
    return asked


def test_a_model_that_cannot_return_the_constant_is_asked_for_what_it_can(tmp_path):
    """The reported case: a discovered output cap of 8,192 was asked for 16,000 anyway."""
    assert _asked(max_tokens=8_192) == [8_000, 8_192, 8_192]


def test_a_cap_above_the_constants_does_not_raise_the_request(tmp_path):
    """The constant is a CEILING, not a target — a 200k-cap model still gets one document's
    worth. Maxing it out would starve the prompt (see endpoints/catalog/limits.py)."""
    assert _asked(max_tokens=200_000) == CONSTANTS


@pytest.mark.parametrize("cap", [0, None, DEFAULT_MODEL_MAX_TOKENS],
                         ids=["zero", "none", "floor"])
def test_an_unresolved_cap_falls_back_to_the_constants(cap):
    """A model the provider does not list gets no discovered cap: resolution hands the pipeline
    the engine floor (`DEFAULT_MODEL_MAX_TOKENS`), and a fake or unset ref hands it a falsy one.
    Either way the request is the constant — clamping to a falsy cap would ask for 0 tokens and
    ship nothing, and the floor is not a licence to ask above the constant."""
    assert _asked(max_tokens=cap) == CONSTANTS
