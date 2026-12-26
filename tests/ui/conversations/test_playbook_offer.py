"""The offer to save a conversation as a playbook, read as ONE sentence where it is composed: the
server writes a fragment and the console the lead-in and the question mark, so neither alone holds
what a person reads. A conversation that ended is asked at its ending, a long one at the composer,
and never both."""

from __future__ import annotations

import re

import pytest
import yaml
from playwright.sync_api import expect

from conversation_page import set_status
from ui_helpers import start_conversation

#: The wrapper is mounted whatever the verdict, so it is what an absence is awaited on.
WRAP = "[data-final-offer]"
FINAL = "[data-pb-final]"
AT_COMPOSER = "[data-pb-offer]"

#: Glue may recur inside one sentence; a content word said twice across the join may not.
GLUE = frozenset({"a", "an", "and", "for", "in", "into", "it", "its", "of", "on", "or", "so",
                  "that", "the", "to", "with"})


def _worked(ui, page, *, turns: int, state: str = "finished", playbook: str = "",
            **status) -> None:
    """An open conversation whose one run took `turns` turns, seeded from `playbook` if one is
    named; `status` is merged into the run's status (`final=True`: its reply was the last)."""
    slug, home = start_conversation(ui, page, "Plan the migration.")
    run_dir = ui.seed_run(slug, "20261105-090000", state, summary="did the thing",
                          home=ui.conversations)
    set_status(run_dir, turn=turns, **status)
    if playbook:
        path = home / "routine.yaml"
        cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
        cfg["playbook"] = {"slug": playbook, "commit": "0" * 8}
        path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    page.reload()


#: Where the offer stands: its hook, its lead-in, and the run that is asked there.
PLACES = {
    "at the ending": (FINAL, "This conversation is done — ", {"turns": 3, "final": True}),
    "at the composer": (AT_COMPOSER, "This conversation did real work — ", {"turns": 23}),
}


@pytest.mark.parametrize("playbook", ["", "research-and-report"], ids=["save", "update"])
@pytest.mark.parametrize("place", PLACES)
def test_the_offer_reads_as_one_sentence(ui, ui_page, place, playbook):
    """One question mark, no sentence ended inside it and no content word said twice, for the new
    playbook and for the one the conversation came from, whose fragment is written separately."""
    hook, lead_in, run = PLACES[place]
    _worked(ui, ui_page, playbook=playbook, **run)
    offer = ui_page.locator(hook)
    expect(offer).to_have_count(1)
    text = offer.inner_text().strip()
    assert text.startswith(lead_in), text
    assert text.endswith("?"), text
    assert text.count("?") == 1, text
    fragment = text[len(lead_in):]
    assert "." not in fragment, text
    assert not fragment[:1].isupper(), text
    words = [w for w in re.findall(r"[a-z]+", text.lower()) if w not in GLUE]
    assert sorted({w for w in words if words.count(w) > 1}) == [], text
    assert (playbook or "playbook") in text, text
    if place == "at the composer" and not playbook:
        assert "23 turns" in text, text


@pytest.mark.parametrize(("playbook", "button"), [
    ("", "＋ save as playbook"), ("research-and-report", "⟳ update playbook: research-and-report")])
def test_the_ending_carries_the_control_the_offer_is_about(ui, ui_page, playbook, button):
    """Saving is reachable where the conversation ends, and one that came from a playbook is offered
    that playbook's update instead of a near-duplicate."""
    _worked(ui, ui_page, turns=3, final=True, playbook=playbook)
    expect(ui_page.locator(WRAP)).to_have_attribute("data-final-offer", "final")
    expect(ui_page.locator(".pb-final").get_by_role("button", name=button)).to_be_visible()


@pytest.mark.parametrize(("run", "verdict", "at_the_ending", "at_the_composer"), [
    ({"turns": 23, "final": True}, "final", 1, 0),
    ({"turns": 23}, "turns", 0, 1),
    ({"turns": 3, "final": True, "state": "running"}, "none", 0, 0),
    ({"turns": 2}, "none", 0, 0),
], ids=["long and ended", "long", "working again", "short"])
def test_a_conversation_is_asked_in_one_place_at_most(ui, ui_page, run, verdict, at_the_ending,
                                                      at_the_composer):
    """An ending outranks a length, so nobody is asked the same question twice on one screen; a
    conversation resumed after its final reply is not done, and a short one is not asked."""
    _worked(ui, ui_page, **run)
    expect(ui_page.locator(WRAP)).to_have_attribute("data-final-offer", verdict)
    expect(ui_page.locator(FINAL)).to_have_count(at_the_ending)
    expect(ui_page.locator(AT_COMPOSER)).to_have_count(at_the_composer)
