"""A blocking question that carries a config change is answered AND applied in the conversation that
asked it: the pinned panel holds the proposal and the one control that applies it."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from conversation_page import HEADER, RUN_TS, seed_transcript
from rsched.core.paths import atomic_write_json
from ui_helpers import start_conversation, stored_config, until

QUESTION = "Raise the digest's turn budget?"


def _parked_on(ui, page, **extra):
    """A conversation whose run waits on a blocking question; `extra` is merged into the record.
    Returns the pinned panel, by its text: applying takes the panel's warning colour away."""
    slug, home = start_conversation(ui, page, "Read my newsletters and digest them.")
    question = {"qid": "q-patch", "mode": "blocking", "question": QUESTION, "options": [],
                "type": "question", "asked": RUN_TS, "routine": slug, "conversation": True,
                **extra}
    atomic_write_json(home / "questions" / "pending" / "q-patch.json", question)
    seed_transcript(home, [HEADER, {"type": "question", "turn": 1, "payload": question}],
                    state="waiting_user", run_id=f"{slug}:{RUN_TS}", question=question)
    page.reload()
    panel = page.locator(".panel", has_text=QUESTION)
    expect(panel).to_be_visible()
    expect(panel).to_have_class(re.compile(r"\bwarn\b"))
    return panel


def test_the_panel_applies_the_change_it_proposes(ui, ui_page):
    """The panel names the routine it would change, says that answering does not apply it, and the
    control works: no second page, and nothing waits on the person afterwards."""
    panel = _parked_on(ui, ui_page, config_patch={"budgets": {"max_turns": 120}},
                       config_target="uir")
    expect(panel).to_contain_text("proposed config change for uir")
    expect(panel).to_contain_text("max_turns")
    expect(panel).to_contain_text("answering never applies it")
    panel.get_by_role("button", name="approve & apply").click()
    expect(panel).to_contain_text("the config change was applied")
    expect(panel).not_to_have_class(re.compile(r"\bwarn\b"))
    until(lambda: stored_config(ui).get("budgets", {}).get("max_turns") == 120,
          what="the patch applied from the chat")


def test_a_change_nothing_can_apply_is_not_offered_and_not_recommended(ui, ui_page):
    """Its target was deleted: the panel draws no control that could only fail, and neither the hint
    nor the line about the run going on sends the reader to one."""
    panel = _parked_on(ui, ui_page, config_patch={"budgets": {"max_turns": 120}},
                       config_target="long-gone", expires="2099-01-01T00:00:00+00:00")
    expect(panel).to_contain_text("no longer holds")
    expect(panel).to_contain_text("nothing can apply this change")
    expect(panel.get_by_role("button", name="approve & apply")).to_have_count(0)
    expect(panel).to_contain_text("the proposed change stays unapplied")
    expect(panel).not_to_contain_text("take the change here")
    expect(panel).not_to_contain_text("unless you take it")


def test_a_question_without_a_change_grows_no_apply_control(ui, ui_page):
    """The panel of every other blocking question offers nothing to apply."""
    panel = _parked_on(ui, ui_page)
    expect(panel.get_by_role("button", name="approve & apply")).to_have_count(0)
    expect(panel).not_to_contain_text("proposed config change")
