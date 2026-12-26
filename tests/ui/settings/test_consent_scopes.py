"""What an account is asked to allow is edited per provider, with what each connected account has
allowed so far beside it."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from rsched.connections import providers, store
from rsched.connections.store import Connection
from rsched.secrets import store as secrets
from settings_page import open_settings_section, own_connections

G = "https://www.googleapis.com/auth/"


@pytest.fixture
def scopes(ui, ui_page, monkeypatch):
    """Open the scope editor of a provider, over one Google account that allowed two scopes of the
    three that are asked for."""
    own_connections(ui, monkeypatch)
    secrets.set_secret("GOOGLE_OAUTH_CLIENT_ID", "746057774400-ui.apps.googleusercontent.com")
    secrets.set_secret("GOOGLE_OAUTH_SCOPES",
                       f"openid {G}gmail.modify {G}googlehealth.sleep.readonly")
    store.set_connection(Connection(provider="google", account="personal", access_token="t",
                                    refresh_token="r", expires_at=0.0, obtained_at=0.0,
                                    scopes=["openid", G + "gmail.modify"], label="personal"))

    def editor(provider: str):
        open_settings_section(ui, ui_page, "connections")
        ui_page.locator(f'[data-scopes-of="{provider}"] summary').click()
        return ui_page.locator(f'[data-scope-editor="{provider}"]')

    return editor


def test_the_scopes_are_edited_against_what_each_account_allowed(ui_page, scopes):
    """The account's line follows every edit, a scope its provider refuses is marked, and each API
    leads to where it is switched on. Saved, the list applies at the next consent, which the page
    says."""
    editor = scopes("google")
    count = editor.locator("[data-scope-count]")
    account = editor.locator('[data-scope-account="personal"]')
    expect(count).to_have_text("3 / 50 scopes")
    expect(editor).to_contain_text("refused by the Health API")
    expect(editor).not_to_contain_text("null")
    expect(editor.locator('[data-scope-group="gmail"]')).to_contain_text("gmail.modify")
    expect(editor.locator('[data-console="apis"]')).to_have_attribute(
        "href", "https://console.cloud.google.com/apis/dashboard?project=746057774400")
    expect(editor.locator('[data-console-api="gmail"]')).to_be_visible()
    expect(editor.locator('[data-console-api="openid"]')).to_have_count(0)
    expect(account).to_contain_text("1 not granted yet")

    editor.locator(f'[data-scope-remove="{G}googlehealth.sleep.readonly"]').click()
    expect(account).to_contain_text("granted exactly this list")
    editor.locator("input").fill("drive")
    editor.get_by_role("button", name="add", exact=True).click()
    expect(count).to_have_text("3 / 50 scopes")
    expect(account).to_contain_text("1 not granted yet")

    editor.locator("[data-scope-save]").click()
    expect(ui_page.locator("#toast")).to_contain_text("reconnect to apply")
    assert providers.authorize_scopes("google") == f"openid {G}gmail.modify {G}drive"


def test_a_provider_that_shares_an_app_says_what_it_may_carry(ui_page, scopes):
    """The Health API refuses a consent that asks for anything else beside it."""
    editor = scopes("google_health")
    expect(ui_page.locator('[data-provider="google_health"]')).to_contain_text("Google Health")
    expect(editor).to_contain_text("only googlehealth.")
    expect(editor).to_contain_text("uses the google OAuth app")
