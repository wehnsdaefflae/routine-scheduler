"""Where the OUTCOME goes in a finish summary — the schema and the outcome-first check agree."""

from __future__ import annotations

from rsched.authoring import outcome_contract
from rsched.config.outcome import OutcomeConfig
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.finish import verifier
from rsched.setup.routine import names_a_measure

CFG = OutcomeConfig.model_validate({
    "principal": "Mark",
    "measures": [{"id": "syncs_pushed", "kind": "count", "better": "higher",
                  "label": "mirror syncs pushed"},
                 {"id": "days_since_push", "kind": "level", "better": "lower",
                  "label": "days since the last push"}],
})


def test_the_generated_done_when_line_puts_the_outcome_where_the_schema_puts_it():
    line = outcome_contract.done_when_line(CFG)
    assert "**Work:**" in line
    assert "leads with the outcome" not in line
    assert "scripts/outcome.py" in line
    for mid in ("syncs_pushed", "days_since_push"):
        assert names_a_measure(line, [mid]), mid       # the setup surface still finds its measures


def test_the_schema_describes_the_two_parts_the_line_names():
    """A sentence in the recipe and one in the schema pointing at different places of the same
    summary leave a run unable to satisfy both."""
    described = ACTION_SCHEMA["properties"]["summary"]["description"]
    assert "TWO labelled parts" in described
    assert "**Work:**" in described and "**Process:**" in described


def test_the_claim_judge_is_told_where_the_outcome_belongs():
    """The judge decides these lines. Shown a two-part summary whose counts sit in `**Work:**`,
    it must not read the schema's own shape as the line's failure."""
    claims = [{"id": "d7", "stage": "", "text": outcome_contract.done_when_line(CFG)}]
    prompt = verifier._prompt(claims, "**Process:** exported 3 files.\n"
                                      "**Work:** syncs_pushed 1 · days_since_push 0.", "tail")
    assert "**Work:**" in prompt
    assert "a two-part summary" in prompt
