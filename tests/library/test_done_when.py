"""A recipe's Done-when section: the lines a run answers for, and what is wrong with one a run could
not answer for."""

from __future__ import annotations

from rsched.library import donewhen

RECIPE = """# Recipe

## Run flow

1. gather, then publish.

## Done when

- d1 · gather — every due source was read, or recorded as unreadable
- d2 · publish — the page is published and read back
- d3 — the ledger records what was decided and why

## Never

- publish unverified numbers
"""


def test_done_when_reads_ids_stages_and_text():
    assert donewhen.parse(RECIPE) == [
        {"id": "d1", "stage": "gather",
         "text": "every due source was read, or recorded as unreadable"},
        {"id": "d2", "stage": "publish", "text": "the page is published and read back"},
        {"id": "d3", "stage": "", "text": "the ledger records what was decided and why"}]


def test_a_recipe_without_the_section_owes_nothing():
    recipe = "# Recipe\n\nDo it.\n"
    assert donewhen.parse(recipe) == [] and donewhen.problems(recipe) == []


def test_done_when_problems_name_format_ids_and_stages():
    bad = RECIPE.replace("- d2 · publish", "- d4 · pubish").replace("- d3 —", "* d3 —")
    found = donewhen.problems(bad, {"gather", "publish"})
    assert any("is not `- d<n>" in p for p in found)
    assert "Done when d4: no stage module stages/pubish.md" in found
    assert "Done when: ids run d1, d2, … in order with no gaps" in found
    assert donewhen.problems(RECIPE, {"gather", "publish"}) == []


def test_an_empty_section_is_a_problem():
    assert "Done when: the section lists no outcome" in donewhen.problems(
        "# R\n\n## Done when\n\n## Never\n\n- x\n")
