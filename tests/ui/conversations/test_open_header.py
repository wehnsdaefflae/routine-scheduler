"""What the header of an open conversation changes in its config: admin, deliberation, bound rules,
folder access."""

from __future__ import annotations

import yaml
from playwright.sync_api import expect

from ui_helpers import (
    picker_ready,
    start_conversation,
    visible_toast,
)


def test_conversation_admin_toggle_sends_token(ui, ui_page):
    """Admin is off until it is clicked: the token is asked for in a dialog and kept for this
    browser session, every message sent while it is on carries it, and switching it off forgets it,
    so the next message carries none."""
    ui_page.goto(f"{ui.url}/#/conversations")
    ui_page.locator(".conv-new textarea").fill("plan the week with the full toolset")
    ui_page.get_by_role("button", name="start conversation").click()
    ui_page.wait_for_url("**/conversations/**")

    admin = ui_page.get_by_role("button", name="admin", exact=True)
    admin.wait_for()                      # the composer mounts after an async fetch
    expect(admin).to_be_visible()                       # off by default: label is plain "admin"
    admin.click()
    # the themed prompt collects the token (no native prompt) — fill it and confirm
    dlg = ui_page.locator(".modal-overlay")
    expect(dlg).to_be_visible()
    dlg.locator("input").fill("s3cret-admin-token")
    dlg.get_by_role("button", name="ok").click()
    expect(ui_page.get_by_role("button", name="admin: on")).to_be_visible()

    # sending now carries the admin header
    with ui_page.expect_request("**/api/conversations/**/message") as req:
        ui_page.locator(".conv-composer textarea").fill("do the thing")
        ui_page.get_by_role("button", name="send", exact=True).click()
    assert req.value.headers.get("x-admin-token") == "s3cret-admin-token"

    # toggle off → the label reverts and the next send carries NO admin header
    ui_page.get_by_role("button", name="admin: on").click()
    expect(ui_page.get_by_role("button", name="admin", exact=True)).to_be_visible()
    with ui_page.expect_request("**/api/conversations/**/message") as req2:
        ui_page.locator(".conv-composer textarea").fill("and again")
        ui_page.get_by_role("button", name="send", exact=True).click()
    assert req2.value.headers.get("x-admin-token") is None


def test_conversation_deliberation_slider(ui, ui_page):
    """Deliberation starts at `standard` like a routine's, and one arrow key saves the new level to
    the conversation's tuning.yaml, never to its config."""
    ui_page.goto(f"{ui.url}/#/conversations")
    ui_page.locator(".conv-new textarea").fill("Deliberation knob playground.")
    ui_page.get_by_role("button", name="start conversation").click()
    ui_page.wait_for_url("**/conversations/**")
    slug = ui_page.url.rsplit("/", 1)[-1]
    conv_dir = ui.conversations / slug
    tuning = yaml.safe_load((conv_dir / "tuning.yaml").read_text(encoding="utf-8"))
    assert tuning["deliberation"] == "standard"       # the conversation default

    ui_page.locator("summary", has_text="capabilities & budgets").click()
    slider = ui_page.locator('.delib input[type="range"]')
    slider.focus()
    slider.press("ArrowRight")                        # standard → deliberate
    expect(visible_toast(ui_page)).to_contain_text("deliberation: deliberate")
    tuning = yaml.safe_load((conv_dir / "tuning.yaml").read_text(encoding="utf-8"))
    assert tuning["deliberation"] == "deliberate"
    raw = yaml.safe_load((conv_dir / "routine.yaml").read_text(encoding="utf-8"))
    assert "deliberation" not in raw                  # config never carries tuning


def test_conversation_header_rule_picker(ui, ui_page):
    """The same picker in the conversation header — the case that motivated it, since a
    conversation shifts topic mid-thread. Binding a rule records the slug and the shared
    endpoint applies it to every reply from here on."""
    import yaml
    _slug, conv_dir = start_conversation(ui, ui_page, "Help me restyle the landing page.")

    # `.conv-caps > summary`, the hook the other browser tests use: the panel nests a disclosure
    # per permission requirement, so a descendant `summary` no longer names one element.
    ui_page.locator(".conv-caps > summary").click()   # ⚙ capabilities & budgets
    picker = ui_page.locator(".rulepicker")
    expect(picker).to_be_visible()
    # conversations start with their default set already ticked
    expect(picker.locator('.rule-bound[data-rule="ask-policy"]')).to_be_visible()
    row = picker.locator('.avail-row[data-rule="interface-craft"]')
    expect(row).to_be_visible()
    row.locator('input[type="checkbox"]').check()
    picker.get_by_role("button", name="apply").click()
    expect(visible_toast(ui_page)).to_contain_text("rules updated")
    held = yaml.safe_load((conv_dir / "routine.yaml").read_text(encoding="utf-8"))["rules"]
    assert "interface-craft" in held


def test_conversation_header_folder_access_edit(ui, ui_page):
    """Folder access can change mid-conversation: a directory picked in the header lands in
    routine.yaml, where the next reply's boot reads it (D82)."""
    extra = ui.tmp / "extra-grant"
    extra.mkdir(exist_ok=True)
    ui_page.goto(f"{ui.url}/#/conversations")
    ui_page.locator(".conv-new textarea").fill("Grant me a folder mid-thread.")
    ui_page.get_by_role("button", name="start conversation").click()
    ui_page.wait_for_url("**/conversations/**")
    slug = ui_page.url.rsplit("/", 1)[-1]
    ui_page.locator("summary", has_text="capabilities & budgets").click()
    # two editors in the panel: read first, write second
    add = ui_page.get_by_role("button", name="+ add directory…").nth(1)
    add.wait_for()
    add.click()
    dlg = ui_page.locator(".modal-overlay")
    expect(dlg).to_be_visible()
    picker_ready(dlg)
    dlg.locator("input").fill(str(extra))
    dlg.locator("input").press("Enter")               # jump to the typed path
    expect(dlg.locator(".dirpicker-list")).to_contain_text("empty directory")
    dlg.get_by_role("button", name="select this folder").click()
    expect(ui_page.locator(".root-row", has_text=str(extra))).to_be_visible()
    ui_page.get_by_role("button", name="save folder access").click()
    expect(visible_toast(ui_page)).to_contain_text("folder access saved")
    cfg = yaml.safe_load((ui.conversations / slug / "routine.yaml").read_text(encoding="utf-8"))
    assert str(extra) in cfg["fs_write_roots"]
    assert cfg.get("fs_read_roots") == []             # the read editor was left empty
