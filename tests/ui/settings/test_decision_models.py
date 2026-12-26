"""The decision models and their endpoints: built from a provider's preset, chosen as defaults, and
probed."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from rsched.secrets import store as secrets
from settings_page import call, open_settings_section, saved


@pytest.fixture
def jev(ui, ui_page):
    """One decision endpoint, "jev-direct", and its model "jev"."""
    call(ui, ui_page, "POST", "decision-endpoints", {"name": "jev-direct", "protocol": "systemone"})
    call(ui, ui_page, "POST", "decision-models",
         {"name": "jev", "endpoint": "jev-direct", "model": "jev-latest"})


def test_a_decision_catalog_is_built_from_the_page(ui, ui_page):
    """A provider's preset fills the endpoint in, a model on it brings its id, and it can be made
    the default for what it can read: a model of text alone is not offered for images."""
    ui_page.set_viewport_size({"width": 1600, "height": 1000})
    open_settings_section(ui, ui_page, "decisions")
    expect(ui_page.locator("#sec-decisions")).to_have_text("Decision endpoints")
    expect(ui_page.locator(".settings-nav .tag", has_text="Decisions")).to_be_visible()
    expect(ui_page.get_by_text("no decision endpoints yet")).to_be_visible()

    add = ui_page.locator("details.panel", has_text="+ add decision endpoint")
    add.locator("summary").click()
    add.get_by_label("provider").select_option("openrouter")
    expect(add.get_by_label("protocol")).to_have_value("systemone")
    expect(add.get_by_label("base_url")).to_have_value("https://openrouter.ai/api/v1")
    add.get_by_role("button", name="add decision endpoint", exact=True).click()
    endpoint = ui_page.locator('[data-decision-endpoint="openrouter"]')
    expect(endpoint).to_contain_text("System One protocol (Jev)")
    expect(endpoint).to_contain_text("✗ missing")            # its key is nowhere yet
    stored = saved(ui).decision_endpoints["openrouter"]
    assert (stored.protocol, stored.base_url, stored.key_var) == (
        "systemone", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY")

    add = ui_page.locator("details.panel", has_text="+ add decision model")
    add.locator("summary").click()
    expect(add.get_by_label("model id")).to_have_value("typesafe/jev-1.13")
    add.get_by_label("name").fill("jev")
    add.get_by_role("button", name="add decision model", exact=True).click()
    row = ui_page.locator('[data-decision-model="jev"]')
    expect(row).to_contain_text("openrouter / typesafe/jev-1.13")
    expect(row.locator(".chip", has_text="text")).to_be_visible()

    ui_page.get_by_label("default decision model").select_option("jev")
    ui_page.get_by_role("button", name="save defaults").click()
    expect(row.locator(".chip", has_text="default")).to_be_visible()
    assert saved(ui).decision_model == "jev"
    expect(ui_page.get_by_label("default for images").locator("option")).to_have_count(1)


@pytest.mark.usefixtures("jev")
def test_a_failed_probe_reads_as_a_failure(ui, ui_page):
    """With no key the provider refuses, and the row names that kind of refusal."""
    open_settings_section(ui, ui_page, "decisions")
    row = ui_page.locator('[data-decision-model="jev"]')
    row.get_by_role("button", name="test").click()
    expect(row.locator(".test-result.bad")).to_contain_text("auth problem")


@pytest.mark.usefixtures("jev")
def test_a_default_the_catalog_lost_is_shown_and_not_blanked(ui, ui_page):
    """A blank picker reads as "none", and saving the other default would then store that."""
    def serve(route):
        got = route.fetch()
        route.fulfill(response=got, json={**got.json(), "decision_model": "gone"})

    ui_page.route("**/api/settings/decisions", serve)
    open_settings_section(ui, ui_page, "decisions")
    picker = ui_page.get_by_label("default decision model")
    expect(picker).to_have_value("gone")
    expect(picker.locator("option:checked")).to_have_text("gone — not one it can use")


def test_a_key_of_its_own_says_which_secret_it_hides(ui, ui_page):
    """The secret would otherwise be changed again and again with no effect."""
    secrets.set_secret("SHADOWED_KEY", "x")
    call(ui, ui_page, "POST", "decision-endpoints", {
        "name": "shady", "protocol": "systemone", "api_key": "k", "key_var": "SHADOWED_KEY"})
    open_settings_section(ui, ui_page, "decisions")
    expect(ui_page.locator('[data-decision-endpoint="shady"]')).to_contain_text(
        "shadows secret SHADOWED_KEY")
