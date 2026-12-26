"""Selecting text in a chat bubble selects the text and not the controls drawn into it: each sits
inside the bubble for its place on the page, so only its style keeps it out of the clipboard."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from conversation_page import finish_event, reply, with_a_reply
from ui_helpers import start_conversation, until

FENCE = "sudo apt install cowsay"
SAID = f"Run this:\n```\n{FENCE}\n```\nthen tell me what it says."
GLYPHS = "↩⧉⑂⟲⚑"

#: Every control a reply carries, and what a person's own message carries of them.
REPLY_CONTROLS = (".refer-btn", ".copy-msg", ".branch-from", ".rewind-msg", ".flag-msg",
                  ".msg-body pre .copy-fence")
USER_CONTROLS = (".refer-btn", ".copy-msg", ".msg-body pre .copy-fence")

#: What the browser would copy once the whole of `node` is selected.
SELECT = """(node) => {
    const range = document.createRange();
    range.selectNodeContents(node);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    return selection.toString();
}"""


def _bubble(ui, page, who: str):
    """The bubble of a reply, or of the person's own message, with a code block in it."""
    if who == "reply":
        with_a_reply(ui, page, events=[finish_event(SAID, authored=True)])
        return reply(page, "then tell me what it says.")
    start_conversation(ui, page, SAID)
    bubble = page.locator(".msg.user")
    expect(bubble).to_contain_text("then tell me what it says.")
    return bubble


@pytest.mark.parametrize(("who", "controls"), [("reply", REPLY_CONTROLS),
                                               ("person", USER_CONTROLS)])
def test_a_selection_takes_the_text_and_none_of_the_controls(ui, ui_page, who, controls):
    """Of the whole bubble and of its code block alone. Each control is asked for its own style too,
    so one that becomes selectable again is named."""
    bubble = _bubble(ui, ui_page, who)
    for control in controls:
        expect(bubble.locator(control)).to_have_count(1)
        style = bubble.locator(control).evaluate("(e) => getComputedStyle(e).userSelect")
        assert style == "none", f"{control} is selectable text"
    for part in (bubble, bubble.locator(".msg-body pre")):
        selected = part.evaluate(SELECT)
        assert FENCE in selected
        assert not set(GLYPHS) & set(selected), selected


def test_the_copy_button_still_copies_the_code_block(ui, ui_page):
    """Out of the selection and still a button: a press puts the block, without the glyph, on the
    clipboard."""
    ui_page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    block = _bubble(ui, ui_page, "reply").locator("pre")
    block.hover()
    block.locator(".copy-fence").click()
    until(lambda: ui_page.evaluate("navigator.clipboard.readText()").strip() == FENCE,
          what="the code on the clipboard", page=ui_page)
