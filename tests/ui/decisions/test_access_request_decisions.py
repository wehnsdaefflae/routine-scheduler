"""An access request answered on the Decisions page: a FOREVER decision is written into the
asking routine's config by the web, and every other one only reaches the run that asked."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from rsched.core.paths import read_json
from ui_helpers import stored_config, until


def _ask(ui, page, entity: str):
    """An open request for `entity`; returns its card."""
    ui.seed_question("uir", "q-access", f"May I use {entity}?", request=[entity])
    page.goto(f"{ui.url}/#/questions")
    card = page.locator(".question-item")
    expect(card).to_be_visible()
    return card


def _press(ui, card, label: str) -> dict:
    """Press the decision named `label`; returns the answer the asking run will read."""
    card.get_by_role("button", name=label, exact=True).click()
    expect(card).to_contain_text("answered")
    answer = ui.routine_dir("uir") / "inbox" / "answer-q-access.json"
    until(answer.is_file, what="the answer file")
    return read_json(answer)


@pytest.mark.parametrize(("label", "decision", "granted"), [
    ("allow forever", "allow_forever", True), ("never", "deny_forever", False)])
def test_a_forever_decision_is_on_record_in_the_routines_config(ui, ui_page, label, decision,
                                                                granted):
    """No run writes its own config, so a forever decision that the web did not write is a decision
    the routine asks for again the next day."""
    card = _ask(ui, ui_page, "secret:NTFY_URL")
    assert _press(ui, card, label)["decision"] == decision
    assert stored_config(ui).get("grants") == {"secret:NTFY_URL": granted}


@pytest.mark.parametrize(("label", "decision"), [
    ("allow once", "allow_once"), ("allow now", "allow_now"), ("deny now", "deny_now")])
def test_a_decision_for_now_leaves_the_config_untouched(ui, ui_page, label, decision):
    """What was allowed or refused for one use or one run must not outlive it: the config is the
    same file, byte for byte."""
    config = ui.routine_dir("uir") / "routine.yaml"
    card = _ask(ui, ui_page, "secret:NTFY_URL")
    before = config.read_bytes()
    assert _press(ui, card, label)["decision"] == decision
    assert config.read_bytes() == before
