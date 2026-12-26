"""The Decisions page draws a proposed recipe revision with a card of its own."""

from __future__ import annotations

from pathlib import Path

from rsched.engine.finish import recipeproposal


def test_the_card_has_its_own_band_rather_than_the_generic_create_it_row():
    """A kind with no band of its own in `pending.js` is drawn as a queued creation, with a
    "create it" button that can only 400. The card lives in
    `static/views/decisions/recipe-card.js`."""
    root = Path(__file__).resolve().parents[2] / "static" / "views" / "decisions"
    card = (root / "recipe-card.js").read_text(encoding="utf-8")
    assert f'export const RECIPE = "{recipeproposal.KIND}"' in card
    assert "/revise" in card and "apply it" in card
    band = (root / "pending.js").read_text(encoding="utf-8")
    assert "kind: RECIPE" in band and "card: recipeCard" in band
