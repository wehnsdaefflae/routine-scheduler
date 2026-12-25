"""Settings must persist the fleet uncensored model with its effort, and clear it back to off."""

from playwright.sync_api import expect

from rsched.config import load_server_config


def test_the_fleet_uncensored_model_persists_and_clears(ui, ui_page):
    headers = {"Authorization": "Bearer ui-test-token"}
    assert ui_page.request.post(f"{ui.url}/api/settings/endpoints", headers=headers,
        data={"name": "free-ep", "kind": "openai"}).ok
    assert ui_page.request.post(f"{ui.url}/api/settings/models", headers=headers,
        data={"name": "free", "endpoint": "free-ep", "model": "free-uncensored"}).ok
    ui_page.goto(f"{ui.url}/#/settings?section=endpoints")
    selector = ui_page.get_by_label("Fleet uncensored model", exact=True)
    expect(selector).to_have_value("")
    selector.select_option("free")
    ui_page.get_by_label("Fleet uncensored effort", exact=True).select_option("max")
    ui_page.get_by_role("button", name="save uncensored model", exact=True).click()
    expect(ui_page.locator("#toast")).to_contain_text("fleet uncensored model → free")
    saved = load_server_config(ui.server_cfg.source)[0]
    assert (saved.system_uncensored_model, saved.system_uncensored_effort) == ("free", "max")
    ui_page.reload()
    expect(selector).to_have_value("free")
    selector.select_option("")
    ui_page.get_by_role("button", name="save uncensored model", exact=True).click()
    expect(ui_page.locator("#toast")).to_contain_text("fleet uncensored model → none")
    saved = load_server_config(ui.server_cfg.source)[0]
    assert (saved.system_uncensored_model, saved.system_uncensored_effort) == ("", "")
