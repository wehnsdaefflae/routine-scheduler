"""The console names every finding a finish can be set aside for. `static/` is no-build and cannot
import the engine, so a category or a verdict the engine adds and the console does not render shows
the operator a deferral with no reason."""

from __future__ import annotations

from rsched.cli.render import accounting_line
from rsched.engine.finish import accounting, recipeproposal
from tree_index import static_texts

CONSOLE = "components/transcript/obs-accounting.js"
HEADLINE = "components/transcript/obs-text.js"


def test_the_console_renders_every_category_of_accounting_gap():
    js = static_texts(".js")[CONSOLE]
    unnamed = [key for key in accounting.problems({}, [], []) if f"found.{key}" not in js]
    assert not unnamed, f"{CONSOLE} renders nothing for {unnamed}"


def test_the_headline_tells_a_field_that_never_arrived_from_an_incomplete_one():
    """The row's own first words say which it was, before the clauses are read."""
    js = static_texts(".js")[HEADLINE]
    assert '(o.accounting.absent || []).length ? "was absent" : "is incomplete"' in js


def test_both_readers_word_a_sound_recipe_as_an_answer():
    """The verdict rides `stopping_update`, whose renderers otherwise say that nothing was owed. The
    console holds the engine's token as a literal, which a rename would desynchronise."""
    line = accounting_line({"revisions": recipeproposal.NONE, "recipe_proposal": "",
                            "run_id": "r:1"})
    assert "recipe sound" in line and "nothing owed" not in line
    js = static_texts(".js")[CONSOLE]
    assert f'p.revisions === "{recipeproposal.NONE}"' in js and "recipe sound" in js
