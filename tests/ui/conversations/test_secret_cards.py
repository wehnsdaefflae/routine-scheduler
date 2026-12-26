"""A conversation's secrets on its own page: the names it keeps for itself, and the dial that says
which names of the central store it may be handed."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from conversation_page import held_grants, open_settings, set_grants
from rsched.secrets import store as secrets
from ui_helpers import start_conversation, visible_toast, watch_requests


def _keep(page, name: str, value: str) -> None:
    """Keep a secret of the conversation's own through its card."""
    page.locator("[data-own-secret-key]").fill(name)
    page.locator("[data-own-secret-value]").fill(value)
    page.locator("[data-own-secret-set]").click()


def _dial(page, name: str):
    return page.locator(f'[data-secret-row="{name}"] select')


def test_a_conversation_keeps_a_secret_of_its_own_and_drops_it(ui, ui_page):
    """The name lands in THIS conversation's store and is marked as shadowing the central one,
    which keeps its value. Removing it takes it away again, and every request of the card goes to
    the conversation: asked of a routine it would look the same and write where nobody reads."""
    secrets.set_secret("IMMICH_EMAIL", "the-shared-one")
    slug, _home = start_conversation(ui, ui_page, "sort the photo library")
    asked = watch_requests(ui_page, re.compile(r"/api/(?!settings/).*/secrets(/|\?|$)"))
    open_settings(ui_page, "[data-own-secret-key]")

    _keep(ui_page, "IMMICH_EMAIL", "mine-only")
    expect(visible_toast(ui_page)).to_contain_text("IMMICH_EMAIL saved")
    row = ui_page.locator('[data-own-secret="IMMICH_EMAIL"]')
    expect(row).to_be_visible()
    expect(row).to_contain_text("overrides the central store")
    assert secrets.load_routine_secrets(slug) == {"IMMICH_EMAIL": "mine-only"}
    assert secrets.load_secrets()["IMMICH_EMAIL"] == "the-shared-one"

    row.get_by_role("button", name="remove").click()
    expect(visible_toast(ui_page)).to_contain_text("IMMICH_EMAIL removed")
    expect(row).to_have_count(0)
    assert secrets.load_routine_secrets(slug) == {}
    assert asked, "the card made no request at all"
    assert all(f"/api/conversations/{slug}/secrets" in url for url in asked), asked


def test_the_exposure_dial_reaches_all_three_states(ui, ui_page):
    """Withheld, exposed and back to asked on first use, which is the ABSENCE of a row. Each change
    writes ONE named row into the conversation's own config and leaves the rest of the mapping
    alone. The toast is what says the write has landed: the dial moves before it."""
    for name in ("NTFY_URL", "ZULIP_API_KEY"):
        secrets.set_secret(name, "fixture-value")
    slug, home = start_conversation(ui, ui_page, "watch the ntfy topic")
    set_grants(home, {"util:signal": False})
    asked = watch_requests(ui_page, re.compile(r"/api/.*/secret-exposure"))
    ui_page.reload()
    open_settings(ui_page, "[data-exposure-card]")
    expect(ui_page.locator('[data-secret-row="NTFY_URL"]')).to_contain_text("NTFY_URL")
    expect(_dial(ui_page, "NTFY_URL")).to_have_value("")

    for value, says, row in (("true", "exposed", {"secret:NTFY_URL": True}),
                             ("false", "withheld", {"secret:NTFY_URL": False}),
                             ("", "asked on first use", {})):
        _dial(ui_page, "NTFY_URL").select_option(value)
        expect(visible_toast(ui_page)).to_contain_text(f"NTFY_URL: {says}")
        assert held_grants(home) == {"util:signal": False, **row}
        expect(_dial(ui_page, "NTFY_URL")).to_have_value(value)
    expect(_dial(ui_page, "ZULIP_API_KEY")).to_have_value("")      # nobody decided this one
    assert asked, "the card made no request at all"
    assert all(f"/api/conversations/{slug}/secret-exposure" in url for url in asked), asked


def test_the_dial_shows_what_was_already_granted(ui, ui_page):
    """A row written elsewhere is the dial's own state when the page loads, and the card of held
    grants reads the same row: offered as undecided, the next change would rest on a false
    reading."""
    secrets.set_secret("NTFY_URL", "fixture-value")
    _slug, home = start_conversation(ui, ui_page, "post the digest")
    set_grants(home, {"secret:NTFY_URL": True})
    ui_page.reload()
    open_settings(ui_page, "[data-exposure-card]")
    expect(_dial(ui_page, "NTFY_URL")).to_have_value("true")
    expect(ui_page.locator('[data-held-row="secret:NTFY_URL"]')).to_have_count(1)


def test_a_name_the_store_no_longer_carries_is_shown_and_can_be_cleared(ui, ui_page):
    """The engine still honours the decision, so the row stays visible, marked as stale, until it is
    taken back."""
    _slug, home = start_conversation(ui, ui_page, "tidy the backlog")
    set_grants(home, {"secret:GONE_KEY": True})
    ui_page.reload()
    open_settings(ui_page, "[data-exposure-card]")
    row = ui_page.locator('[data-secret-row="GONE_KEY"]')
    expect(row).to_have_count(1)
    expect(row).to_contain_text("stale entry")
    _dial(ui_page, "GONE_KEY").select_option("")
    expect(row).to_have_count(0)
    assert held_grants(home) == {}
