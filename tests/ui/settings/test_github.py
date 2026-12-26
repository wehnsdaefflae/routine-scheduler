"""Connecting GitHub by a code a person enters there, and an answer that lands after the reader has
left Settings, which must not touch the page they are on."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from settings_page import open_settings_section, toast
from ui_helpers import held_requests, round_trip, until


@pytest.fixture(autouse=True)
def _not_connected(ui_page):
    """The daemon's own answer asks a command-line tool, which takes its time."""
    ui_page.route("**/api/settings/github",
                  lambda r: r.fulfill(json={"gh": True, "connected": False}))


def test_the_code_is_shown_until_the_account_is_connected(ui, ui_page):
    """While it waits the flow's id is in the address, so that a reload finds it again. Connected,
    the account is named and the id is gone."""
    answers = [{"status": "pending"}, {"status": "connected", "login": "octo"}]
    ui_page.route("**/api/settings/github/device-start", lambda r: r.fulfill(json={
        "flow_id": "f1", "user_code": "ABCD-1234", "verification_uri": "https://x",
        "interval": 0.2}))
    ui_page.route("**/api/settings/github/device-poll",
                  lambda r: r.fulfill(json=answers.pop(0)))
    open_settings_section(ui, ui_page, "github")
    ui_page.get_by_role("button", name="connect GitHub").click()
    expect(ui_page.get_by_text("ABCD-1234")).to_be_visible()
    expect(ui_page).to_have_url(re.compile("flow=f1"))
    expect(toast(ui_page)).to_contain_text("GitHub connected as octo")
    expect(ui_page).not_to_have_url(re.compile("flow="))


@pytest.mark.parametrize("late", ["a section", "a code"])
def test_an_answer_that_lands_late_leaves_the_next_pages_address_alone(ui, ui_page, late):
    """The page writes where it is into the address, and an answer of the page before would write
    its own section there."""
    pattern, method = (("**/api/settings/endpoints", "GET") if late == "a section"
                       else ("**/api/settings/github/device-start", "POST"))
    with held_requests(ui_page, pattern, method=method) as held:
        ui_page.goto(f"{ui.url}/#/settings?section="
                     + ("secrets" if late == "a section" else "github"))
        if late == "a code":
            ui_page.get_by_role("button", name="connect GitHub").click()
        until(lambda: held, what="the answer to be waited for", page=ui_page)
        ui_page.evaluate("location.hash = '#/help'")
        expect(ui_page.locator("#view h1")).to_have_text("Help")
        if late == "a code":
            held.pop().fulfill(json={"flow_id": "f-late", "user_code": "ABCD",
                                     "verification_uri": "https://x"})
    round_trip(ui_page)
    assert ui_page.url.endswith("#/help"), ui_page.url
