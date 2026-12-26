"""Connected accounts: a provider is ready once its app and the console's own address are known, and
an account is bound where it is used, on a routine's page or in a conversation's settings."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from conversation_page import open_settings
from rsched.connections import store
from rsched.connections.store import Connection
from rsched.core.paths import read_yaml
from rsched.secrets import store as secrets
from settings_page import open_settings_section, own_connections, saved_file, toast
from ui_helpers import start_conversation, unfold, until

CALLBACK = "https://host.ts.net/oauth/callback"


@pytest.fixture(autouse=True)
def _own_accounts(ui, monkeypatch):
    own_connections(ui, monkeypatch)


def test_a_provider_can_be_connected_once_the_consoles_address_is_known(ui, ui_page):
    """The provider sends the person back to this address, so without one the button stays disabled.
    Saved, it is stored, and the exact address to register is shown."""
    secrets.set_secret("NOTION_OAUTH_CLIENT_ID", "cid-ui")
    open_settings_section(ui, ui_page, "connections")
    notion = ui_page.locator('[data-provider="notion"]')
    expect(notion).to_contain_text("Notion")
    expect(notion).to_contain_text("app configured")
    expect(ui_page.locator('[data-provider-link="notion"]')).to_have_attribute(
        "href", "https://www.notion.so/my-integrations")
    expect(ui_page.locator("[data-conn-empty]")).to_contain_text("none yet")
    connect = notion.get_by_role("button", name="connect")
    expect(connect).to_be_disabled()

    address = ui_page.locator("[data-conn-url]")
    address.locator("input").fill("https://host.ts.net")
    address.get_by_role("button", name="save").click()
    expect(ui_page.locator("[data-conn-callback]")).to_have_text(CALLBACK)
    expect(address.locator("input")).to_have_value("https://host.ts.net")
    expect(connect).to_be_enabled()
    assert saved_file(ui)["public_url"] == "https://host.ts.net"


def test_an_address_that_cannot_be_copied_says_so(ui, ui_page):
    """Over plain http a browser has no clipboard, and "copied" would send the reader off with
    nothing."""
    ui.server_cfg.public_url = "https://host.ts.net"
    ui_page.add_init_script(
        "Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true })")
    open_settings_section(ui, ui_page, "connections")
    ui_page.locator("[data-conn-callback]").locator("xpath=..").get_by_role(
        "button", name="copy").click()
    expect(toast(ui_page)).to_contain_text("clipboard blocked")


@pytest.mark.parametrize("home", ["routine", "conversation"])
def test_a_connected_account_is_bound_where_it_is_used(ui, ui_page, home):
    """One card in both places. A routine's change waits for its one accept, a conversation's is
    saved at once, and either lands in the config that its runs read."""
    store.set_connection(Connection(provider="notion", account="acme", access_token="AT"))
    row = '[data-conn-row="notion"]'
    if home == "routine":
        config = ui.routine_dir("uir") / "routine.yaml"
        ui_page.goto(f"{ui.url}/#/routine/uir")
        unfold(ui_page)
        ui_page.locator(f"{row} select").select_option("acme")
        ui_page.locator(".accept-bar [data-accept]").click()
        expect(toast(ui_page)).to_contain_text("accepted")
    else:
        _slug, home = start_conversation(ui, ui_page, "read my notion pages")
        config = home / "routine.yaml"
        open_settings(ui_page, row)
        ui_page.locator(f"{row} select").select_option("acme")
        ui_page.get_by_role("button", name="save connections").click()
        expect(toast(ui_page)).to_contain_text("connections saved")
    until(lambda: read_yaml(config).get("connections") == {"notion": "acme"},
          what="the bound account")
