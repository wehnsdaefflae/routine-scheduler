"""A button's action is sent once however fast it is pressed: the button is disabled while the
request is out, says what became of it, and can be pressed again."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from conversation_page import open_settings
from settings_page import open_settings_section, set_secret, toast
from ui_helpers import held_requests, round_trip, start_conversation, until


def _press_twice(page, button, pattern, method: str) -> None:
    """Two presses while the first one's request is held: one request, and a button that waits for
    it. The request is let through at the end."""
    with held_requests(page, pattern, method=method) as held:
        button.dblclick()
        until(lambda: held, what="the request of the press", page=page)
        expect(button).to_be_disabled()
        round_trip(page)
        assert len(held) == 1, f"{len(held)} requests for one action"


@pytest.mark.parametrize("control", ["server settings", "finish setup", "a conversation's accounts"])
def test_a_double_press_sends_once(ui, ui_page, control):
    """Sent twice, a save says so twice, and a one-off is done twice."""
    if control == "server settings":
        open_settings_section(ui, ui_page, "server")
        button = ui_page.get_by_role("button", name="save server settings")
        _press_twice(ui_page, button, "**/api/settings/server", "PUT")
        expect(toast(ui_page)).to_contain_text("server settings saved")
        expect(button).to_be_enabled()
    elif control == "finish setup":
        (ui.tmp / ".setup-complete").unlink()
        ui_page.goto(f"{ui.url}/#/settings")
        button = ui_page.get_by_role("button", name="finish setup")
        _press_twice(ui_page, button, "**/api/setup/complete", "POST")
        expect(toast(ui_page)).to_contain_text("setup complete")
        expect(button).to_have_count(0)
        assert (ui.tmp / ".setup-complete").exists()
    else:
        slug, _home = start_conversation(ui, ui_page, "bind my accounts")
        open_settings(ui_page, "button:has-text('save connections')")
        button = ui_page.get_by_role("button", name="save connections")
        _press_twice(ui_page, button, re.compile(rf"/api/conversations/{slug}$"), "PATCH")
        expect(button).to_be_enabled()


def test_a_double_press_on_a_delete_asks_once(ui, ui_page):
    """Its question is part of the action, so there is one dialog and not two on top of each other.
    Pressed twice in one go, since a pointer's second press lands on the first dialog."""
    open_settings_section(ui, ui_page, "secrets")
    row = set_secret(ui_page, "DOUBLE_PROBE", "x")
    row.get_by_role("button", name="delete").evaluate("b => { b.click(); b.click(); }")
    dialog = ui_page.get_by_role("dialog")
    expect(dialog).to_have_count(1)
    dialog.get_by_role("button", name="delete").click()
    expect(row).to_have_count(0)


def test_a_refused_action_says_why_and_can_be_tried_again(ui, ui_page):
    """The reason is shown as an error, and the button is not left dead by it."""
    open_settings_section(ui, ui_page, "server")
    button = ui_page.get_by_role("button", name="save server settings")
    pattern = re.compile(r"/api/settings/server$")
    ui_page.route(pattern, lambda r: r.fulfill(status=409, json={"detail": "refused by the test"})
                  if r.request.method == "PUT" else r.fallback())
    button.click()
    expect(ui_page.locator("#toast.err:not([hidden])")).to_contain_text("refused by the test")
    expect(button).to_be_enabled()
    ui_page.unroute(pattern)
    button.click()
    expect(toast(ui_page)).to_contain_text("server settings saved")
