"""Settings forms that go wrong half-way: what a refused save keeps, what an answer landing late may
still touch, and what a stored value the catalog lacks looks like."""

from __future__ import annotations

import re

import pytest
import yaml
from playwright.sync_api import expect

from rsched.connections import store
from rsched.secrets import store as secrets
from ui_helpers import release, until

HEADERS = {"Authorization": "Bearer ui-test-token"}
HOST_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIPinnedKey"


def _refuse(page, pattern, method="PUT"):
    """Answer every `method` request to `pattern` with a refusal; the bodies it carried."""
    seen = []

    def handle(route):
        if route.request.method != method:
            route.fallback()
            return
        seen.append(route.request.post_data_json)
        route.fulfill(status=400, json={"detail": "refused by the test"})

    page.route(pattern, handle)
    return seen


def _hold(page, pattern, method="GET"):
    """Hold every `method` request to `pattern`; the held routes."""
    held = []
    page.route(pattern, lambda route: held.append(route)
               if route.request.method == method else route.fallback())
    return held


def _toast(page):
    return page.locator("#toast:not([hidden])")


# ---- a secret leaves its field with the request that carries it ------------------------------

def test_a_refused_secret_keeps_its_name_and_not_its_value(ui, ui_page):
    ui_page.goto(f"{ui.url}/#/settings?section=secrets")
    seen = _refuse(ui_page, "**/api/settings/secrets")
    key = ui_page.get_by_placeholder("KEY (e.g. CLAUDE_CODE_OAUTH_TOKEN)")
    value = ui_page.locator('textarea[placeholder="value"]')
    key.fill("REFUSED_KEY")
    value.fill("s3cret")
    value.locator("xpath=..").get_by_role("button", name="set", exact=True).click()
    expect(_toast(ui_page)).to_contain_text("refused by the test")
    assert seen == [{"key": "REFUSED_KEY", "value": "s3cret"}]
    expect(key).to_have_value("REFUSED_KEY")
    expect(value).to_have_value("")


def test_a_refused_map_entry_keeps_its_names_and_not_its_value(ui, ui_page):
    ui_page.goto(f"{ui.url}/#/settings?section=secrets")
    seen = _refuse(ui_page, "**/api/settings/secrets/FTP_SOURCES/entry")
    ui_page.locator('[data-add="map-entry"] summary').click()
    field = lambda name: ui_page.locator(f'[data-map-entry="{name}"]')  # noqa: E731
    field("key").fill("FTP_SOURCES")
    field("name").fill("acme")
    field("value").fill('{"pass": s3cret}')
    save = ui_page.get_by_role("button", name="add / replace entry")
    save.click()                                  # a typo is not sent, says so without quoting it
    expect(_toast(ui_page)).to_have_text("the entry value must be valid JSON")
    expect(field("value")).to_have_value('{"pass": s3cret}')
    field("value").fill('{"pass": "s3cret"}')
    save.click()
    expect(_toast(ui_page)).to_contain_text("refused by the test")
    assert seen == [{"name": "acme", "value": {"pass": "s3cret"}}]
    expect(field("key")).to_have_value("FTP_SOURCES")
    expect(field("name")).to_have_value("acme")
    expect(field("value")).to_have_value("")


@pytest.mark.parametrize(("section", "route", "body"), [
    ("endpoints", "endpoints", {"name": "keyed", "kind": "openai"}),
    ("decisions", "decision-endpoints", {"name": "keyed", "protocol": "systemone"})])
def test_a_refused_endpoint_key_is_not_kept(ui, ui_page, section, route, body):
    assert ui_page.request.post(f"{ui.url}/api/settings/{route}", headers=HEADERS, data=body).ok
    ui_page.goto(f"{ui.url}/#/settings?section={section}")
    card = ui_page.locator("div.panel", has=ui_page.locator("strong", has_text="keyed")).first
    seen = _refuse(ui_page, f"**/api/settings/{route}/keyed")
    box = card.locator('input[type="password"]')
    box.fill(" sk-s3cret ")
    card.get_by_role("button", name="save key").click()
    expect(_toast(ui_page)).to_contain_text("refused by the test")
    assert [b["api_key"] for b in seen] == ["sk-s3cret"]
    expect(box).to_have_value("")


# ---- an answer that lands late ---------------------------------------------------------------

def test_a_section_still_loading_does_not_write_into_the_next_pages_url(ui, ui_page):
    # the real answer asks the gh CLI, which can take longer than this test waits
    ui_page.route("**/api/settings/github", lambda r: r.fulfill(json={"gh": True, "connected": False}))
    pattern = "**/api/settings/endpoints"
    held = _hold(ui_page, pattern)
    ui_page.goto(f"{ui.url}/#/settings?section=secrets")
    until(lambda: held, what="the endpoints read", page=ui_page)
    ui_page.evaluate("location.hash = '#/help'")
    expect(ui_page.locator("#view h1")).to_have_text("Help")
    release(ui_page, pattern, held)
    ui_page.wait_for_timeout(500)
    assert "section=" not in ui_page.url, ui_page.url


def test_a_github_code_landing_late_does_not_write_into_the_next_pages_url(ui, ui_page):
    ui_page.route("**/api/settings/github", lambda r: r.fulfill(json={"gh": True, "connected": False}))
    held = _hold(ui_page, "**/api/settings/github/device-start", "POST")
    ui_page.goto(f"{ui.url}/#/settings?section=github")
    ui_page.get_by_role("button", name="connect GitHub").click()
    until(lambda: held, what="the device-start POST", page=ui_page)
    ui_page.evaluate("location.hash = '#/help'")
    expect(ui_page.locator("#view h1")).to_have_text("Help")
    held[0].fulfill(json={"flow_id": "f-late", "user_code": "ABCD", "verification_uri": "https://x"})
    ui_page.wait_for_timeout(500)
    assert "flow=" not in ui_page.url, ui_page.url


def test_the_github_flow_reports_the_account_and_drops_its_id_from_the_url(ui, ui_page):
    answers = [{"status": "pending"}, {"status": "connected", "login": "octo"}]
    ui_page.route("**/api/settings/github", lambda r: r.fulfill(json={"gh": True, "connected": False}))
    ui_page.route("**/api/settings/github/device-start", lambda r: r.fulfill(json={
        "flow_id": "f1", "user_code": "ABCD-1234", "verification_uri": "https://x", "interval": 0.2}))
    ui_page.route("**/api/settings/github/device-poll", lambda r: r.fulfill(json=answers.pop(0)))
    ui_page.goto(f"{ui.url}/#/settings?section=github")
    ui_page.get_by_role("button", name="connect GitHub").click()
    expect(ui_page.get_by_text("ABCD-1234")).to_be_visible()
    expect(ui_page).to_have_url(re.compile("flow=f1"))
    expect(_toast(ui_page)).to_contain_text("GitHub connected as octo")
    expect(ui_page).not_to_have_url(re.compile("flow="))


# ---- what a card says ------------------------------------------------------------------------

def test_a_pointer_to_a_model_the_catalog_lacks_stays_selected_and_marked(ui, ui_page):
    """A blank picker would let the next save of the effort alone drop the stored name."""
    ui.server_cfg.system_tool_call_model = "ghost"
    ui_page.goto(f"{ui.url}/#/settings?section=endpoints")
    picker = ui_page.get_by_label("Fleet tool-call model", exact=True)
    expect(picker).to_have_value("ghost")
    expect(picker.locator("option:checked")).to_have_text("ghost (unavailable)")


def test_a_decision_endpoints_inline_key_says_which_secret_it_hides(ui, ui_page):
    secrets.set_secret("SHADOWED_KEY", "x")
    assert ui_page.request.post(f"{ui.url}/api/settings/decision-endpoints", headers=HEADERS,
        data={"name": "shady", "protocol": "systemone", "api_key": "k",
              "key_var": "SHADOWED_KEY"}).ok
    ui_page.goto(f"{ui.url}/#/settings?section=decisions")
    expect(ui_page.locator('[data-decision-endpoint="shady"]')).to_contain_text(
        "shadows secret SHADOWED_KEY")


def test_a_saved_endpoint_is_asked_for_its_models_again(ui, ui_page):
    """A listing refused for want of a key must not outlive the save that supplies it."""
    assert ui_page.request.post(f"{ui.url}/api/settings/endpoints", headers=HEADERS,
        data={"name": "relist", "kind": "openai", "base_url": "http://127.0.0.1:1/v1"}).ok
    answers = [{"ok": False, "error": "check its key"}, {"ok": True, "ids": ["alpha-1"]}]
    ui_page.route("**/api/settings/endpoints/relist/model-ids",
                  lambda r: r.fulfill(json=answers.pop(0)))
    ui_page.goto(f"{ui.url}/#/settings?section=endpoints")
    card = ui_page.locator("div.panel", has=ui_page.locator("strong", has_text="relist")).first
    expect(card).to_contain_text("check its key")
    card.locator('input[type="password"]').fill("sk-new")
    card.get_by_role("button", name="save key").click()
    expect(card).to_contain_text("1 offered by this endpoint")


def test_a_copy_without_a_clipboard_says_so(ui, ui_page, monkeypatch):
    """A console on plain http has no clipboard: "copied" would send the reader off with nothing."""
    monkeypatch.setattr(store, "connections_path", lambda: ui.tmp / "connections.json")
    ui.server_cfg.public_url = "https://host.ts.net"
    ui_page.add_init_script(
        "Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true })")
    ui_page.goto(f"{ui.url}/#/settings?section=connections")
    ui_page.locator("[data-conn-callback]").locator("xpath=..").get_by_role("button", name="copy").click()
    expect(_toast(ui_page)).to_contain_text("clipboard blocked")


# ---- the machine set-up dialog ---------------------------------------------------------------

def _to_account_step(ui, ui_page, name="box"):
    ui_page.route("**/api/settings/machines/scan",
                  lambda r: r.fulfill(json={"ok": True, "host_key": HOST_KEY}))
    ui_page.goto(f"{ui.url}/#/settings?section=machines")
    ui_page.locator("[data-mach-wizard-open]").click()
    wiz = ui_page.locator("[data-mach-wizard]")
    wiz.get_by_placeholder("host name or IP, e.g. 192.168.0.50").fill("box.lan")
    wiz.get_by_placeholder("name", exact=True).fill(name)
    wiz.locator("[data-wiz-next]").click()
    return wiz


def test_the_dialog_does_not_replace_a_machine_that_has_the_name(ui, ui_page):
    assert ui_page.request.put(f"{ui.url}/api/settings/machines/box", headers=HEADERS,
        data={"name": "box", "host": "10.0.0.9", "user": "gpu", "exclusive": True}).ok
    wiz = _to_account_step(ui, ui_page)
    expect(wiz.locator("[data-wiz-out]")).to_contain_text("already a machine called box")
    expect(wiz).to_contain_text("Step 1 of 4")
    raw = yaml.safe_load((ui.tmp / "config.yaml").read_text(encoding="utf-8"))["machines"]["box"]
    assert raw["host"] == "10.0.0.9" and raw["exclusive"] is True


def test_a_key_that_lands_after_back_leaves_the_account_step_alone(ui, ui_page):
    held = _hold(ui_page, "**/api/settings/machines/box/key", "POST")
    wiz = _to_account_step(ui, ui_page)
    wiz.locator("[data-wiz-next]").click()
    until(lambda: held, what="the key request", page=ui_page)
    wiz.get_by_role("button", name="back").click()
    expect(wiz).to_contain_text("Step 2 of 4")
    held[0].fulfill(json={"generated": True, "key_var": "BOX_SSH_KEY"})
    ui_page.wait_for_timeout(300)
    expect(wiz.get_by_placeholder("account name")).to_be_visible()
    expect(wiz.get_by_placeholder("password")).to_have_count(0)


def test_a_refused_login_drops_the_password_and_a_closed_dialog_lists_the_machine(ui, ui_page):
    ui_page.route("**/api/settings/machines/box/key", lambda r: r.fulfill(
        json={"generated": True, "key_var": "BOX_SSH_KEY"}))
    seen = _refuse(ui_page, "**/api/settings/machines/box/install", "POST")
    wiz = _to_account_step(ui, ui_page)
    wiz.locator("[data-wiz-next]").click()
    wiz.get_by_placeholder("admin account, e.g. mark").fill("root-ish")
    wiz.get_by_placeholder("password").fill("pw-s3cret")
    wiz.locator("[data-wiz-next]").click()
    expect(_toast(ui_page)).to_contain_text("refused by the test")
    assert [b["password"] for b in seen] == ["pw-s3cret"]
    expect(wiz.locator("[data-wiz-out]")).to_have_text("")   # not still "logging in…"
    expect(wiz.get_by_placeholder("password")).to_have_value("")
    expect(wiz.get_by_placeholder("admin account, e.g. mark")).to_have_value("root-ish")
    wiz.get_by_title("close").click()              # saved at step 2, so the table must show it
    expect(ui_page.locator('[data-mach="box"]')).to_contain_text("agent@box.lan")


def test_a_machine_saved_as_the_dialog_closed_is_listed(ui, ui_page):
    held = _hold(ui_page, "**/api/settings/machines/box", "PUT")
    wiz = _to_account_step(ui, ui_page)
    wiz.locator("[data-wiz-next]").click()
    until(lambda: held, what="the machine save", page=ui_page)
    wiz.get_by_title("close").click()
    expect(wiz).to_have_count(0)
    held[0].continue_()
    expect(ui_page.locator('[data-mach="box"]')).to_contain_text("agent@box.lan")
