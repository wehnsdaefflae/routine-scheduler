"""The chat echo bubble's own controls: revise and withdraw a queued message (D139)."""

from __future__ import annotations

import json
import re

from playwright.sync_api import expect

from ui_helpers import hold_requests, release, start_conversation, until


def _queued(conv_dir):
    """What the model would read: the still-queued conversation messages, oldest first."""
    out = []
    for p in sorted((conv_dir / "inbox").glob("msg-*.json")):
        rec = json.loads(p.read_text(encoding="utf-8"))
        if rec.get("via") == "conversation":
            out.append((p.stem, rec))
    return out


def test_a_queued_message_can_be_revised_from_its_own_bubble(ui, ui_page):
    """The revised text replaces the old one in the SAME file, so the message keeps its
    place in the queue and the model reads one message, not two."""
    _slug, conv_dir = start_conversation(ui, ui_page, "Plan the trip.")

    composer = ui_page.locator(".conv-view textarea").last
    composer.fill("book teh 9:40 train")
    ui_page.get_by_role("button", name="send").click()

    bubble = ui_page.locator(".msg.user.pending")
    expect(bubble).to_be_visible()
    queued = _queued(conv_dir)
    assert len(queued) == 1 and "teh 9:40" in queued[0][1]["text"]
    msg_id = queued[0][0]

    bubble.get_by_role("button", name="revise").click()
    box = bubble.locator("textarea.pending-edit")
    expect(box).to_be_visible()
    box.fill("book the 9:40 train")
    bubble.get_by_role("button", name="save").click()

    expect(ui_page.locator(".msg.user.pending")).to_contain_text("the 9:40 train")
    after = _queued(conv_dir)
    assert len(after) == 1, "a revision rewrites the message, it never adds a second one"
    assert after[0][0] == msg_id, "same file, so the queue position holds"
    assert after[0][1]["text"] == "book the 9:40 train"
    assert after[0][1]["edited"], "the revision is stamped"


def test_a_queued_message_can_be_withdrawn_before_the_model_reads_it(ui, ui_page):
    _slug, conv_dir = start_conversation(ui, ui_page, "Plan the trip.")

    composer = ui_page.locator(".conv-view textarea").last
    composer.fill("never mind this one")
    ui_page.get_by_role("button", name="send").click()

    bubble = ui_page.locator(".msg.user.pending")
    expect(bubble).to_be_visible()
    assert len(_queued(conv_dir)) == 1

    bubble.get_by_role("button", name="withdraw").click()

    expect(ui_page.locator(".msg.user.pending")).to_have_count(0)
    assert _queued(conv_dir) == [], "the delivery is gone — the model never sees it"


def test_a_message_read_while_its_revision_is_saved_reports_no_error(ui, ui_page):
    """The model can pick the message up while the revision is on its way: the bubble is gone by the
    time the server answers, and that answer is still a success."""
    ui_page.goto(f"{ui.url}/#/help")
    ui_page.wait_for_selector("#view h1")
    held = hold_requests(ui_page, re.compile(r"/api/conversations/c/messages/m1$"))
    ui_page.evaluate("""async () => {
      const { createEcho } = await import('/static/views/conversations/echo.js');
      const echo = window.__echo = createEcho('c');
      document.querySelector('#view').append(echo.node);
      echo.show('teh train', 'm1');
    }""")
    bubble = ui_page.locator(".msg.user.pending")
    bubble.get_by_role("button", name="revise").click()
    bubble.locator("textarea").fill("the train")
    bubble.get_by_role("button", name="save").click()
    until(lambda: held, what="the revision", page=ui_page)
    ui_page.evaluate("""() => window.__echo.settle(
      { type: 'user_injection', payload: { text: 'teh train' } })""")
    expect(bubble).to_have_count(0)
    held[0].fulfill(json={"ok": True})
    expect(ui_page.locator("#toast")).to_contain_text("revised")
    expect(ui_page.locator("#toast.err")).to_have_count(0)
    expect(bubble).to_have_count(0)


def test_ctrl_enter_twice_sends_one_message(ui, ui_page):
    """The box keeps its text until the server has it, so a second Ctrl+Enter meanwhile sent the
    same message again."""
    _slug, conv_dir = start_conversation(ui, ui_page, "Plan the trip.")
    sends = re.compile(r"/api/conversations/[^/]+/message$")
    held = hold_requests(ui_page, sends)
    composer = ui_page.locator(".conv-composer textarea")
    composer.fill("book the train")
    composer.press("Control+Enter")
    until(lambda: held, what="the send", page=ui_page)
    composer.press("Control+Enter")
    ui_page.wait_for_timeout(300)
    sent = len(held)
    release(ui_page, sends, held)        # before the assertion: a held request blocks the teardown
    assert sent == 1
    expect(ui_page.locator(".msg.user.pending")).to_be_visible()
    assert len(_queued(conv_dir)) == 1
