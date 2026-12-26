"""A model's effort in a conversation: chosen before it starts and changed in its header."""

from __future__ import annotations

import json
import re

import yaml
from playwright.sync_api import expect

from ui_helpers import (
    start_conversation,
    until,
)


def _levels(select) -> list[str]:
    return [o.get_attribute("value") for o in select.locator("option").all()]


def test_the_composer_sends_efforts_with_the_new_conversation(ui, ui_page):
    ui_page.goto(f"{ui.url}/#/conversations")
    ui_page.wait_for_selector(".conv-setup", state="attached")
    ui_page.evaluate("() => { document.querySelector('.conv-setup').open = true; }")
    ui_page.locator('.conv-setup select[data-effort-role="main"]').select_option("high")
    ui_page.locator(".conv-new textarea").fill("think hard about this")
    with ui_page.expect_request(lambda r: r.method == "POST"
                                and r.url.endswith("/api/conversations")) as sent:
        ui_page.get_by_role("button", name="start conversation").click()
    body = sent.value.post_data or ""
    assert re.search(r'name="efforts"\r\n\r\n(\{[^}]*\})', body), body
    efforts = json.loads(re.search(r'name="efforts"\r\n\r\n(\{[^}]*\})', body).group(1))
    assert efforts == {"main": "high"}
    ui_page.wait_for_url("**/conversations/**")
    slug = ui_page.url.rsplit("/", 1)[-1]
    saved = yaml.safe_load((ui.conversations / slug / "routine.yaml").read_text(encoding="utf-8"))
    assert saved["efforts"] == {"main": "high"}


def test_the_conversation_header_changes_effort_without_a_model_change(ui, ui_page):
    slug, conv = start_conversation(ui, ui_page, "a conversation to raise the effort of")
    picker = ui_page.locator('.conv-model select[title="main reasoning effort"]')
    expect(picker).to_be_visible()
    picker.select_option("max")
    with ui_page.expect_request(lambda r: r.method == "PATCH"
                                and r.url.endswith(f"/api/conversations/{slug}")) as sent:
        ui_page.locator(".conv-model").get_by_role("button", name="apply").click()
    assert sent.value.post_data_json["efforts"] == {"main": "max"}
    until(lambda: yaml.safe_load((conv / "routine.yaml").read_text()).get("efforts")
          == {"main": "max"}, what="the saved conversation effort")


def test_a_header_save_carries_the_roles_it_did_not_change(ui, ui_page):
    """The server replaces the role maps whole, so a save that changed one effort must send every
    stored role again: the supervisor's, and a tool-call model and effort of its own."""
    slug, conv = start_conversation(ui, ui_page, "a conversation with roles of its own")
    path = conv / "routine.yaml"
    until(path.exists, what="the conversation's config", page=ui_page)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw |= {"models": {"tool_call": "m", "supervisor": "m"}, "efforts": {"tool_call": "low"}}
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    ui_page.reload()
    line = ui_page.locator(".conv-model")
    expect(line.locator('select[title*="supervisor"]')).to_have_value("m")
    line.locator('select[title="main reasoning effort"]').select_option("max")
    with ui_page.expect_request(lambda r: r.method == "PATCH"
                                and r.url.endswith(f"/api/conversations/{slug}")) as sent:
        line.get_by_role("button", name="apply").click()
    assert sent.value.post_data_json == {
        "models": {"tool_call": "m", "supervisor": "m"},
        "efforts": {"main": "max", "tool_call": "low"}}
