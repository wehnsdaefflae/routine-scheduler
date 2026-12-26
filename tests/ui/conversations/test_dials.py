"""The capability dials of a conversation: on its own page and in the composer that starts one."""

from __future__ import annotations

import yaml
from playwright.sync_api import expect

from rsched.permissions.capabilities import (
    SETTING_DEFAULTS,
)
from ui_helpers import start_conversation, until

SETTINGS = tuple(SETTING_DEFAULTS)            # confirm, rule_confirm, remind_confirm, runs, reminders


def _dial(scope, key):
    return scope.locator(f'select[data-setting="{key}"]')


def _stored(path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_an_untouched_conversation_panel_saves_what_it_loaded(ui, ui_page):
    """The header's save sends the WHOLE mapping, settings included — so a dial resting on a
    value the conversation does not hold would rewrite it on a save nobody meant as a change.
    Untouched, the save must send back exactly the settings the conversation's file holds."""
    slug, _conv_dir = start_conversation(ui, ui_page, "look into this")
    path = ui.conversations / slug / "routine.yaml"
    before = _stored(path)["capabilities"]
    ui_page.locator(".conv-caps > summary").click()
    panel = ui_page.locator(".conv-caps")
    expect(_dial(panel, "runs")).to_have_value(before["runs"])
    expect(_dial(panel, "reminders")).to_have_value(before["reminders"])

    with ui_page.expect_request(lambda r: r.method == "PUT"
                                and r.url.endswith(f"/api/conversations/{slug}/permissions")) as sent:
        ui_page.get_by_role("button", name="save permissions").click()
    body = sent.value.post_data_json["capabilities"]
    assert {k: body[k] for k in SETTINGS} == {k: before[k] for k in SETTINGS}
    expect(ui_page.locator("#toast:not([hidden])")).to_contain_text("permissions saved")
    after = _stored(path)["capabilities"]
    assert {k: after[k] for k in SETTINGS} == {k: before[k] for k in SETTINGS}


def test_a_conversation_dial_change_is_saved(ui, ui_page):
    slug, _conv_dir = start_conversation(ui, ui_page, "look into this")
    path = ui.conversations / slug / "routine.yaml"
    ui_page.locator(".conv-caps > summary").click()
    panel = ui_page.locator(".conv-caps")
    _dial(panel, "runs").select_option("all")
    expect(_dial(panel, "remind_confirm")).to_be_hidden()
    _dial(panel, "reminders").select_option("global")
    _dial(panel, "remind_confirm").select_option("creations")
    ui_page.get_by_role("button", name="save permissions").click()
    until(lambda: _stored(path)["capabilities"].get("remind_confirm") == "creations",
          what="the saved conversation dials")
    caps = _stored(path)["capabilities"]
    assert (caps["runs"], caps["reminders"]) == ("all", "global")


def test_the_composer_dials_govern_the_first_reply(ui, ui_page):
    """Reply #1 fires on create, so the composer's dials are read then — a later change from
    the header would miss it."""
    ui_page.goto(f"{ui.url}/#/conversations")
    composer = ui_page.locator(".conv-setup")
    composer.locator("summary").first.click()      # the pre-start settings start closed
    expect(_dial(composer, "reminders")).to_be_visible()
    _dial(composer, "reminders").select_option("local")
    _dial(composer, "runs").select_option("all")
    ui_page.locator(".conv-new textarea").fill("read the earlier runs")
    ui_page.get_by_role("button", name="start conversation").click()
    ui_page.wait_for_url("**/conversations/**")
    slug = ui_page.url.rsplit("/", 1)[-1]
    caps = _stored(ui.conversations / slug / "routine.yaml")["capabilities"]
    assert (caps["runs"], caps["reminders"]) == ("all", "local")
