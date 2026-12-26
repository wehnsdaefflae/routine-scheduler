"""The hash names the page: a known address renders it with its breadcrumb, an unknown one goes to
the landing page, a broken one is no reason to stop, and coming back reads anew."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from ui_helpers import until, watch_requests


def test_the_console_boots_signed_in_and_draws_the_routines(ui, ui_page):
    """The page's frame, the token kept in this browser and a real read, in one: `ui_page` fails on
    any uncaught error of it."""
    ui.seed_run("uir", "20260714-070000", "finished", summary="all done")
    ui_page.goto(f"{ui.url}/#/routines")
    expect(ui_page.locator("#view h1")).to_have_text(re.compile("Routines"))
    expect(ui_page.locator("table.list")).to_contain_text("Test uir")
    assert "rsched" in ui_page.title().lower()


@pytest.mark.parametrize("address", ["#/playground", "#/routine/", "#/run/not-a-run"])
def test_an_address_no_page_has_goes_to_the_landing_page(ui, ui_page, address):
    """An old bookmark must not leave an empty page behind."""
    ui_page.goto(f"{ui.url}/{address}")
    expect(ui_page.locator(".conv-new textarea")).to_have_count(1)
    expect(ui_page.locator("[data-nav=conversations]")).to_have_class(re.compile(r"\bactive\b"))
    assert address not in ui_page.url


def test_a_broken_escape_in_a_link_still_routes(ui, ui_page):
    """The breadcrumb decodes each part of the address, and decoding throws on a truncated or
    hand-typed escape. It shows such a part as typed, and a well-formed one decoded."""
    ui_page.goto(f"{ui.url}/#/help/%E0%A4%A")
    expect(ui_page.locator("#view h1")).to_have_text("Help")
    expect(ui_page.locator("#crumbs")).to_contain_text("%E0%A4%A")
    ui_page.evaluate("location.hash = '#/library/rule%2Fx'")
    expect(ui_page.locator("#crumbs")).to_contain_text("rule/x")


def test_coming_back_to_the_routines_reads_them_again(ui, ui_page):
    """What a routine has waiting moves while the reader is elsewhere, so a page is drawn from a new
    read and not from what it showed when it was left."""
    ui_page.goto(f"{ui.url}/#/routines")
    expect(ui_page.locator("table.list")).to_be_visible()
    ui_page.locator('.topbar nav a[data-nav="messages"]').click()
    expect(ui_page.locator("#view h1")).to_have_text(re.compile("Messages"))
    reads = watch_requests(ui_page, re.compile("/api/routines$"))
    ui_page.locator('.topbar nav a[data-nav="dashboard"]').click()
    expect(ui_page.locator("table.list")).to_be_visible()
    until(lambda: reads, what="the read on coming back", page=ui_page)
