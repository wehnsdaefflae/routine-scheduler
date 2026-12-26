"""A result handed back into a conversation, by one of its branches or by a detached task, is a card
that names who sent it and links what landed, never the person's own words."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from conversation_page import REPLY_EVENTS, seed_transcript
from ui_helpers import start_conversation

SAID = "option B wins, because of the cost curve"

#: Who hands back: the delivery's channel, its opening words, what the card's label calls it, and
#: the link to the sender. A detached task has no page a reader would open from here.
SENDERS = {
    "branch": ("[branch handed back] The branch “Cost curve” handed its result back to you.",
               "branch", "#/conversations/c-sender"),
    "background": ("[background task handed back] The task “Cost curve” finished.",
                   "background task", None),
}


@pytest.mark.parametrize("via", SENDERS)
def test_a_hand_back_is_a_card_with_its_files(ui, ui_page, via):
    """The card names the channel and the sender, repeats the result and opens each landed file from
    the record rather than from a name in the prose."""
    opening, label, link = SENDERS[via]
    _slug, home = start_conversation(ui, ui_page, "Weigh the two options.")
    rel = f"artifacts/from-{via}/verdict.md"
    (home / rel).parent.mkdir(parents=True, exist_ok=True)
    (home / rel).write_text("the whole comparison", encoding="utf-8")
    seed_transcript(home, [*REPLY_EVENTS, {
        "type": "user_injection", "ts": "2026-08-27T11:00:00+00:00",
        "payload": {"text": f"{opening}\n\n{SAID}\n\nCollected into your artifacts/: {rel}",
                    "via": via,
                    "handback": {"slug": "c-sender", "name": "Cost curve", "paths": [rel]}}}])
    ui_page.reload()

    card = ui_page.locator(".handback-card")
    expect(card).to_be_visible()
    # the label alone: the hint below it also names the other channel
    expect(card.locator(".evlabel")).to_contain_text(label)
    if via == "background":
        expect(card.locator(".evlabel")).not_to_contain_text("branch")
    expect(card).to_contain_text("handed back")
    expect(card).to_contain_text("Cost curve")
    expect(card).to_contain_text(SAID)
    expect(card.locator("a")).to_have_count(1 if link else 0)
    if link:
        expect(card.locator("a")).to_have_attribute("href", link)
    expect(ui_page.locator(".msg.user", has_text="handed back")).to_have_count(0)

    chip = card.locator(".attach-chip")
    expect(chip).to_have_count(1)
    expect(chip).to_have_attribute("title", rel)
    chip.click()
    expect(ui_page.locator(".art-viewer")).to_contain_text("the whole comparison")
