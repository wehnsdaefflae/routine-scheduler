"""The composer of a conversation: starting and continuing one, slash commands, referring to an
earlier message, which key sends, and what a sent message is recognised by."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from ui_helpers import open_conversation_setup as open_setup
from ui_helpers import (
    round_trip,
    until,
    visible_toast,
)


def test_conversation_composer(ui, ui_page):
    ui_page.clock.install()
    open_setup(ui, ui_page)
    # the pre-start settings are exposed as titled sections (the same section
    # vocabulary the routine page uses), not buried in one opaque "capabilities & budgets"
    # disclosure. Each must be a visible <h2> on the composer before the conversation starts.
    for section in ("Model", "Budgets", "Deliberation", "Permissions & capabilities"):
        expect(ui_page.get_by_role("heading", name=section, exact=True)).to_be_visible()
    ui_page.locator(".conv-new textarea").fill(
        "Plan my week: gather the calendar, draft a schedule.")
    ui_page.get_by_role("button", name="start conversation").click()

    ui_page.wait_for_url("**/conversations/**")
    slug = ui_page.url.rsplit("/", 1)[-1]
    conv_dir = ui.conversations / slug
    assert (conv_dir / "instruction.md").read_text(encoding="utf-8").startswith("Plan my week")
    assert ui.runner.fired and ui.runner.fired[-1] == (slug, "conversation")
    # the first message is seeded into the chat immediately
    expect(ui_page.locator(".msg.user").first).to_contain_text("Plan my week")

    # a follow-up lands in the inbox and wakes the conversation through the runner
    ui_page.locator(".conv-composer textarea").fill("also include the gym")
    ui_page.locator(".conv-composer").get_by_role("button", name="send", exact=True).click()
    expect(visible_toast(ui_page)).to_be_visible()
    # The composer clears the textarea and the server persists the inbox file only AFTER the
    # apiUpload round-trip resolves; a toast alone (any lingering toast satisfies to_be_visible
    # under xdist load) is NOT proof the send landed. Poll for the file itself — the standing
    # anti-flake rule for disk asserts — so this does not read the inbox before the write lands.
    until(lambda: len(list((conv_dir / "inbox").glob("msg-*.json"))) == 1)
    messages = list((conv_dir / "inbox").glob("msg-*.json"))
    assert len(messages) == 1
    assert "gym" in messages[0].read_text(encoding="utf-8")

    # the sent message is echoed into the chat AT ONCE as a pending bubble — no
    # transcript event carries it until the woken leg boots (the stub never boots one) —
    # and the echo must SURVIVE the ~700ms post-send remount instead of vanishing with it.
    pending = ui_page.locator(".msg.user.pending")
    expect(pending).to_contain_text("also include the gym")
    expect(pending.locator(".pending-hint")).to_contain_text("sent")
    ui_page.clock.run_for(1200)      # past the remount that may follow a send
    round_trip(ui_page)
    expect(pending).to_contain_text("also include the gym")


def test_conversation_slash_commands(ui, ui_page):
    """The chat composer's command surface: the reference panel lists actions + utils,
    typing / opens autocomplete, accepting fills the input, and a sent command is flagged
    for engine execution instead of going to the model as prose."""
    ui_page.goto(f"{ui.url}/#/conversations")
    ui_page.locator(".conv-new textarea").fill("Command playground.")
    ui_page.get_by_role("button", name="start conversation").click()
    ui_page.wait_for_url("**/conversations/**")
    slug = ui_page.url.rsplit("/", 1)[-1]

    # the reference panel next to the input
    ui_page.get_by_role("button", name="/ commands").click()
    help_panel = ui_page.locator(".cmd-help")
    expect(help_panel).to_be_visible()
    expect(help_panel).to_contain_text("/read_file <path>")
    expect(help_panel).to_contain_text("dir-tree")          # a seed util made the list

    # autocomplete on "/": filter, click to accept, util names complete after "/util "
    composer_input = ui_page.locator(".conv-composer textarea")
    composer_input.fill("/re")
    suggest = ui_page.locator(".cmd-suggest")
    expect(suggest).to_be_visible()
    # the dropdown floats over the chat — an undefined CSS token would render it
    # transparent, so the background is pinned as OPAQUE
    bg = suggest.evaluate("el => getComputedStyle(el).backgroundColor")
    assert bg not in ("rgba(0, 0, 0, 0)", "transparent"), f"dropdown background is {bg}"
    suggest.locator(".cs-item", has_text="/read_file").click()
    expect(composer_input).to_have_value("/read_file ")
    composer_input.fill("/util dir")
    expect(suggest.locator(".cs-item", has_text="/util dir-tree")).to_be_visible()

    # a sent command is marked for the engine to EXECUTE, and the toast confirms the turn
    # stays with the user (no reply handed to the model — a plain message would say "waking")
    composer_input.fill("/read_file instruction.md")
    ui_page.locator(".conv-composer").get_by_role("button", name="send", exact=True).click()
    expect(visible_toast(ui_page)).to_contain_text("you keep the turn")
    flagged = [json.loads(m.read_text(encoding="utf-8"))
               for m in (ui.conversations / slug / "inbox").glob("msg-*.json")]
    command = next(d for d in flagged if d.get("command"))
    assert command["text"] == "/read_file instruction.md"
    # a bare word (not a known /kind) is NOT flagged — it would hand the turn to the model
    assert all("read_file" in d["text"] or not d.get("command") for d in flagged)


def test_conversation_refer_to_message(ui, ui_page):
    """Messenger-style 'refer to' in chat: ↩ on a message primes the composer chip, ✕ drops
    it, and a sent message leads with the quoted reference line."""
    ui_page.goto(f"{ui.url}/#/conversations")
    ui_page.locator(".conv-new textarea").fill("Sort my reading list.")
    ui_page.get_by_role("button", name="start conversation").click()
    ui_page.wait_for_url("**/conversations/**")
    slug = ui_page.url.rsplit("/", 1)[-1]

    # the seeded instruction bubble carries the hover ↩ — clicking primes the chip
    ui_page.locator(".msg.user .refer-btn").first.click()
    ref = ui_page.locator(".composer-ref")
    expect(ref).to_be_visible()
    expect(ref).to_contain_text("my earlier message: Sort my reading list.")
    ref.get_by_role("button").click()               # ✕ drops the reference
    expect(ref).to_be_hidden()

    # primed again, the sent text leads with the quoted reference line
    ui_page.locator(".msg.user .refer-btn").first.click()
    ui_page.locator(".conv-composer textarea").fill("start with the papers")
    ui_page.locator(".conv-composer").get_by_role("button", name="send", exact=True).click()
    expect(visible_toast(ui_page)).to_be_visible()
    messages = list((ui.conversations / slug / "inbox").glob("msg-*.json"))
    assert len(messages) == 1
    # exact match matters: multipart encodes newlines CRLF and the API must canonicalize
    # to \n, or every stored chat message would carry \r into the engine's context
    text = json.loads(messages[0].read_text(encoding="utf-8"))["text"]
    assert text == ("> re my earlier message: Sort my reading list.\n\n"
                    "start with the papers"), repr(text)


def test_typed_body_matches_attachment_dressed_injection(ui, ui_page):
    """The optimistic echo clears when the event arrives, by comparing the TYPED words of both: the
    event's text is dressed with a reference line and an attachment block, so a raw comparison
    would leave a second bubble beside the real message for good (R473)."""
    ui_page.goto(f"{ui.url}/#/conversations")
    dressed = "what's KEY_VAR? do we need a share?\n\n[attached files]\n- attachments/x.png\n"
    got = ui_page.evaluate(
        "d => import('/static/views/conversations/bubbles.js').then(m => m.typedBody(d))", dressed)
    assert got == "what's KEY_VAR? do we need a share?"
    # a plain message passes through unchanged
    plain = ui_page.evaluate(
        "d => import('/static/views/conversations/bubbles.js').then(m => m.typedBody(d))", "hi there ")
    assert plain == "hi there"


def test_enter_newline_ctrl_enter_sends(ui, ui_page):
    """Enter is a newline and Ctrl+Enter (or Cmd+Enter) sends; Shift+Enter must not, because a
    message is prose of several lines."""
    ui_page.goto(f"{ui.url}/#/conversations")
    ui_page.locator(".conv-new textarea").fill("keyboard playground")
    ui_page.get_by_role("button", name="start conversation").click()
    ui_page.wait_for_url("**/conversations/**")
    composer = ui_page.locator(".conv-composer textarea")
    composer.wait_for()
    composer.fill("line one")
    composer.press("Enter")                 # stays local: a newline, not a send
    composer.press_sequentially("line two")
    assert "\n" in composer.input_value(), "plain Enter must insert a newline"
    composer.press("Shift+Enter")           # the OLD chord: must no longer send
    assert composer.input_value(), "Shift+Enter must not send (it used to) — field was cleared"
    with ui_page.expect_request("**/api/conversations/**/message") as req:
        composer.press("Control+Enter")     # THIS is the send
    assert req.value.method == "POST"


def test_model_pickers_label_window_sizes(ui, ui_page):
    """A model with a tight window says so in both pickers, the composer's and the header's,
    because the choice is made there and the limit bites much later (R128)."""
    ui_page.goto(f"{ui.url}/#/conversations")
    opt = ui_page.locator('option[value="m"]').first
    opt.wait_for(state="attached")
    text = opt.text_content() or ""
    assert "ctx" in text and "tight window" in text

    # the header switcher on an existing conversation carries the same labeling
    ui_page.locator(".conv-new textarea").fill("label check")
    ui_page.get_by_role("button", name="start conversation").click()
    ui_page.wait_for_url("**/conversations/**")
    head_opt = ui_page.locator('.conv-model option[value="m"]').first
    head_opt.wait_for(state="attached")
    assert "ctx" in (head_opt.text_content() or "")
