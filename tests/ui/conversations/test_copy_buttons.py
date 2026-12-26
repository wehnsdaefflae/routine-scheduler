"""The copy buttons of a chat message and of a code block in it."""

from __future__ import annotations

from playwright.sync_api import expect


def test_chat_message_copy_button(ui, ui_page):
    """Every chat bubble carries a copy button that puts the message's SOURCE text on the
    clipboard, not its rendering."""
    ui_page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    ui_page.goto(f"{ui.url}/#/conversations")
    ui_page.locator(".conv-new textarea").fill("Copy me: the quick brown fox.")
    ui_page.get_by_role("button", name="start conversation").click()
    ui_page.wait_for_url("**/conversations/**")
    bubble = ui_page.locator(".msg.user").first
    expect(bubble).to_contain_text("Copy me")
    bubble.hover()
    bubble.locator(".copy-msg").click()
    got = ui_page.evaluate("navigator.clipboard.readText()")
    assert "Copy me: the quick brown fox." in got


def test_code_fence_copy_button(ui, ui_page):
    """A code block inside a bubble has its own copy button, which copies that block alone; the
    bubble's still copies the whole message (F385)."""
    ui_page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    ui_page.goto(f"{ui.url}/#/conversations")
    ui_page.locator(".conv-new textarea").fill(
        "run this:\n```\nsudo apt install cowsay\n```\nthen tell me")
    ui_page.get_by_role("button", name="start conversation").click()
    ui_page.wait_for_url("**/conversations/**")
    pre = ui_page.locator(".msg.user").first.locator("pre")
    pre.hover()
    pre.locator(".copy-fence").click()
    got = ui_page.evaluate("navigator.clipboard.readText()")
    assert got.strip() == "sudo apt install cowsay"
