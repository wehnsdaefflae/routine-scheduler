"""The Settings page as a browser test finds it: a section of it open, the catalog it edits, and the
config file that must hold what was saved."""

from __future__ import annotations

import yaml
from playwright.sync_api import expect

from rsched.config import ServerConfig, load_server_config
from rsched.connections import store
from ui_helpers import TOKEN

KEY_NAME = "KEY (e.g. CLAUDE_CODE_OAUTH_TOKEN)"

#: An address nothing answers at, for an endpoint that must never be reached.
NOWHERE = "http://127.0.0.1:1/v1"


def open_settings_section(ui, page, section: str) -> None:
    page.goto(f"{ui.url}/#/settings?section={section}")
    page.wait_for_selector(f"#sec-{section}")


def call(ui, page, method: str, path: str, body: dict) -> None:
    """One write through the API as the operator, for what a test finds already there."""
    answer = page.request.fetch(f"{ui.url}/api/settings/{path}", method=method, data=body,
                                headers={"Authorization": f"Bearer {TOKEN}"})
    assert answer.ok, answer.text()


def add_models(ui, page, *names: str, endpoint: str = "ep") -> None:
    """An endpoint and these models on it; the model `x` is served there as `x-id`."""
    call(ui, page, "POST", "endpoints", {"name": endpoint, "kind": "openai", "base_url": NOWHERE})
    for name in names:
        call(ui, page, "POST", "models", {"name": name, "endpoint": endpoint,
                                          "model": f"{name}-id"})


def card(page, name: str):
    """The card headed `name`. The panel around the cards holds the name too, and comes first."""
    return page.locator("div.panel", has=page.locator("strong", has_text=name)).last


def edit_model(page, name: str):
    """The model's card with its fields unfolded."""
    model = card(page, name)
    model.get_by_text("edit fields", exact=True).click()
    return model


def saved(ui) -> ServerConfig:
    """The configuration as the daemon would load it, from the file and not from the page."""
    return load_server_config(ui.server_cfg.source)[0]


def saved_file(ui) -> dict:
    return yaml.safe_load((ui.tmp / "config.yaml").read_text(encoding="utf-8"))


def fill_secret(page, name: str, value: str):
    """Type a secret into its form; returns the button that stores it."""
    page.get_by_placeholder(KEY_NAME).fill(name)
    field = page.locator('textarea[placeholder="value"]')
    field.fill(value)
    return field.locator("xpath=..").get_by_role("button", name="set", exact=True)


def set_secret(page, name: str, value: str):
    """Store a secret through its form; returns its row."""
    fill_secret(page, name, value).click()
    row = page.locator("tr", has_text=name)
    expect(row).to_have_count(1)
    return row


def own_connections(ui, monkeypatch) -> None:
    """Keep connected accounts in the test's own directory."""
    monkeypatch.setattr(store, "connections_path", lambda: ui.tmp / "connections.json")


def refuse(page, pattern: str, method: str = "PUT") -> list[dict]:
    """Answer every `method` request to `pattern` with a refusal; the bodies they carried."""
    seen: list[dict] = []

    def handle(route):
        if route.request.method != method:
            route.fallback()
            return
        seen.append(route.request.post_data_json)
        route.fulfill(status=400, json={"detail": "refused by the test"})

    page.route(pattern, handle)
    return seen


def toast(page):
    return page.locator("#toast:not([hidden])")
