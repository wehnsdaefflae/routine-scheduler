"""The conversation's header saves what was changed, once per press, and says what became of it."""

from __future__ import annotations

import re

import yaml
from playwright.sync_api import expect

from ui_helpers import (
    confirm_modal,
    held_requests,
    round_trip,
    start_conversation,
    until,
    visible_toast,
)


def _name(conv_dir) -> str:
    return yaml.safe_load((conv_dir / "routine.yaml").read_text(encoding="utf-8")).get("name", "")


def _retitle(title, text: str) -> None:
    title.fill(text)
    title.evaluate("el => el.blur()")


def test_a_title_renamed_back_is_saved(ui, ui_page):
    """Edited in place and saved when it loses the focus, back to an earlier title too. A cleared
    title is none, so the heading shows the current one again."""
    _slug, conv_dir = start_conversation(ui, ui_page, "Plan the trip.")
    title = ui_page.locator(".conv-h1")
    expect(title).not_to_have_text("")
    original = title.inner_text().strip()

    _retitle(title, "Trip, renamed")
    until(lambda: _name(conv_dir) == "Trip, renamed", what="the rename to land")
    _retitle(title, original)
    until(lambda: _name(conv_dir) == original, what="the rename back to land")

    # a cleared title is no title: the heading puts the current one back instead of lying
    _retitle(title, "")
    expect(title).to_have_text(original)
    assert _name(conv_dir) == original


def test_a_deletion_that_left_the_home_in_the_machine_says_so(ui, ui_page):
    """The conversation is gone from the console, so nothing else could tell that its files are not."""
    slug, _conv_dir = start_conversation(ui, ui_page, "Plan the trip.")
    ui_page.route(re.compile(rf"/api/conversations/{slug}$"), lambda r: r.fulfill(
        json={"ok": True, "home_kept": "the broker is away"})
        if r.request.method == "DELETE" else r.continue_())
    ui_page.get_by_role("button", name="delete", exact=True).click()
    confirm_modal(ui_page, "delete")
    expect(visible_toast(ui_page)).to_contain_text("was kept: the broker is away")
    expect(ui_page).to_have_url(re.compile(r"#/conversations$"))


def test_a_double_click_saves_once(ui, ui_page):
    """The button is dead while its save is out, and the toast says that a reply in progress takes
    the new budgets over, because it does."""
    slug, _conv_dir = start_conversation(ui, ui_page, "Plan the trip.")
    ui_page.locator("summary", has_text="capabilities & budgets").click()
    save = ui_page.get_by_role("button", name="save budgets")
    with held_requests(ui_page, re.compile(rf"/api/conversations/{slug}$")) as held:
        save.dblclick()
        until(lambda: held, what="the save", page=ui_page)
        round_trip(ui_page)
        assert [route.request.method for route in held] == ["PATCH"]
        expect(save).to_be_disabled()
    expect(save).to_be_enabled()
    expect(ui_page.locator("#toast:not([hidden])")).to_have_text(
        "budgets saved — they cap EACH reply; one in progress takes them over at its next turn")


def test_a_refused_save_says_so_and_frees_the_button(ui, ui_page):
    """The server's reason is shown and the button works again: a swallowed refusal reads as a save.
    """
    slug, _conv_dir = start_conversation(ui, ui_page, "Plan the trip.")
    ui_page.locator("summary", has_text="capabilities & budgets").click()
    ui_page.route(re.compile(rf"/api/conversations/{slug}$"), lambda route: route.fulfill(
        status=422, json={"detail": "a budget of that size is refused"}))
    save = ui_page.get_by_role("button", name="save budgets")
    save.click()
    expect(ui_page.locator("#toast.err")).to_contain_text("a budget of that size is refused")
    expect(save).to_be_enabled()
