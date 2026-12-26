"""The access decisions a conversation has on record, on its own page: what it was granted forever
and what was declined forever, each in a card of its own that puts one entity back to undecided."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from conversation_page import held_grants, open_settings, set_grants
from ui_helpers import start_conversation, visible_toast, watch_requests

#: One card per half of the same mapping: its hooks, the decision its rows record, the route it
#: asks, and what it says when it is empty.
CARDS = {
    "held": ("[data-held-card]", "data-held-row", True, "grants", "nothing granted forever"),
    "declined": ("[data-declined-card]", "data-declined-row", False, "declined",
                 "nothing declined"),
}


@pytest.mark.parametrize("name", CARDS)
def test_a_card_shows_its_own_half_and_clears_one_row(ui, ui_page, name):
    """The row the operator's forever left is on the page, and one press returns ONE entity to
    undecided: the other rows of the mapping stay, whichever card they are in. The card is shared
    with the routine page, so the requests are watched: asked of a routine it would look the same
    and work on nobody."""
    card, row_hook, decision, route, _empty = CARDS[name]
    slug, home = start_conversation(ui, ui_page, "watch the ntfy topic")
    set_grants(home, {"secret:NTFY_URL": decision, "action:shell": decision,
                      "util:signal": not decision})
    asked = watch_requests(ui_page, re.compile(rf"/api/.*/{route}(/|\?|$)"))
    ui_page.reload()
    open_settings(ui_page, card)

    def row(entity):
        return ui_page.locator(f'[{row_hook}="{entity}"]')

    expect(row("secret:NTFY_URL")).to_have_count(1)
    expect(row("secret:NTFY_URL")).to_be_visible()
    expect(row("secret:NTFY_URL")).to_contain_text("secret:NTFY_URL")
    expect(row("action:shell")).to_be_visible()
    expect(row("util:signal")).to_have_count(0)
    other = CARDS["declined" if name == "held" else "held"][1]
    expect(ui_page.locator(f'[{other}="util:signal"]')).to_have_count(1)

    row("secret:NTFY_URL").get_by_role("button", name="remove").click()
    expect(visible_toast(ui_page)).to_contain_text("secret:NTFY_URL")
    expect(row("secret:NTFY_URL")).to_have_count(0)
    expect(row("action:shell")).to_be_visible()
    assert held_grants(home) == {"action:shell": decision, "util:signal": not decision}
    assert asked, "the card made no request at all"
    assert all(f"/api/conversations/{slug}/{route}" in url for url in asked), asked


def test_an_empty_card_says_so(ui, ui_page):
    """Both cards are always mounted: that nothing is on record has to be readable too, and an
    absent card says nothing."""
    start_conversation(ui, ui_page, "draft the release note")
    open_settings(ui_page, "[data-held-card]")
    for card, _row, _decision, _route, empty in CARDS.values():
        expect(ui_page.locator(card)).to_have_count(1)
        expect(ui_page.locator(card)).to_contain_text(empty)
