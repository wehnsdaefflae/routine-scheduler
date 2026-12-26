"""The Settings page's endpoints and models, driven to the instance's config.yaml, and the page's
groups when a read fails."""

from __future__ import annotations

import yaml
from playwright.sync_api import expect

from ui_helpers import (
    confirm_modal,
)


def _server_yaml(ui) -> dict:
    return yaml.safe_load((ui.tmp / "config.yaml").read_text(encoding="utf-8"))


def test_settings_endpoints_crud(ui, ui_page):
    ui_page.goto(f"{ui.url}/#/settings?section=endpoints")

    # CREATE an endpoint
    add = ui_page.locator("details.panel", has_text="+ add endpoint")
    add.locator("summary").click()
    add.locator('input[placeholder="name (e.g. openrouter)"]').fill("vllm")
    add.locator('input[placeholder="https://host/v1"]').fill("http://10.0.0.5:8000/v1")
    add.get_by_label("Context window (tokens, fallback)").fill("65536")
    add.get_by_role("button", name="add endpoint", exact=True).click()
    card = ui_page.locator(".panel", has=ui_page.locator("strong", has_text="vllm")).first
    expect(card).to_contain_text("http://10.0.0.5:8000/v1")
    assert _server_yaml(ui)["endpoints"]["vllm"]["base_url"] == "http://10.0.0.5:8000/v1"
    assert _server_yaml(ui)["endpoints"]["vllm"]["context_tokens"] == 65536
    # the credential-source indicator: no key anywhere (hermetic secrets) → keyless label
    expect(card).to_contain_text("credential in use:")
    expect(card).to_contain_text("keyless local backends")

    # UPDATE it (edit fields → save changes)
    card.locator("summary", has_text="edit fields").click()
    card.locator('input[placeholder="https://host/v1"]').fill("http://10.0.0.6:8000/v1")
    card.get_by_role("button", name="save changes").click()
    # Wait for the list to RE-RENDER with the persisted value before reading config.yaml.
    # The save handler runs `await api(PUT); toast(...); await load()`, so the card header only
    # shows the new base_url once load() has re-fetched post-write. Asserting on a lingering
    # toast instead (the CREATE toast may still be on screen) races the config write and flakes
    # under xdist — the DOM re-render is the reliable "the save round-tripped" signal.
    expect(card).to_contain_text("http://10.0.0.6:8000/v1")
    assert _server_yaml(ui)["endpoints"]["vllm"]["base_url"] == "http://10.0.0.6:8000/v1"

    # CREATE a catalog model bound to it
    addm = ui_page.locator("details.panel", has_text="+ add model")
    addm.locator("summary").click()
    addm.locator('input[placeholder="name (e.g. gpt-4o)"]').fill("llama")
    addm.locator("select").first.select_option("vllm")
    addm.locator('input[placeholder="model id (e.g. openai/gpt-4o)"]').fill("meta/llama-3")
    addm.get_by_label("Context window (tokens)", exact=True).fill("131072")
    addm.get_by_role("button", name="add model", exact=True).click()
    expect(ui_page.locator("strong", has_text="llama").first).to_be_visible()
    models = _server_yaml(ui)["models"]
    assert models["llama"]["context_tokens"] == 131072
    assert models["llama"] == {"endpoint": "vllm", "model": "meta/llama-3"} \
        or models["llama"]["endpoint"] == "vllm"

    # the system-model blurb states the role-fallback behaviour; matched by its heading
    expect(ui_page.locator(".panel", has=ui_page.get_by_text("System model", exact=True)))\
        .to_contain_text("any role a routine leaves unset falls back to this system model")

    # max_tokens audit flag: unset → the ⚠ chip; setting a real value clears the flag.
    # Fallbacks are PICKED from the catalog, so a self-referencing chain is now unreachable
    # through the UI rather than merely refused after a round trip: llama's own picker lists the
    # other catalog model but never llama itself (ordering/removal flows live in
    # tests/ui/settings/test_model_fallbacks.py; the server-side refusal stays pinned in
    # tests/config/test_server_config.py).
    model_card = ui_page.locator(".panel",
                                 has=ui_page.locator("strong", has_text="llama")).last
    expect(model_card).to_contain_text("⚠ max_tokens")
    model_card.locator("summary", has_text="edit fields").click()
    model_card.locator("label.field", has_text="max_tokens (output)").locator("input").fill("8192")
    picker = model_card.locator("label.field", has_text="fallbacks") \
        .get_by_label("add a fallback model")
    assert "llama" not in picker.locator("option").all_inner_texts(), \
        "a model must never offer itself as its own fallback"
    model_card.get_by_role("button", name="save changes").click()
    model_card = ui_page.locator(".panel",
                                 has=ui_page.locator("strong", has_text="llama")).last
    expect(model_card).not_to_contain_text("⚠ max_tokens")   # auto-waits for the reload
    assert _server_yaml(ui)["models"]["llama"]["max_tokens"] == 8192

    # DELETE the model, then the endpoint (each behind the themed confirm dialog).
    # .last = the INNERMOST matching panel (the card), not the section wrapper around it.
    model_card = ui_page.locator(".panel",
                                 has=ui_page.locator("strong", has_text="llama")).last
    model_card.get_by_role("button", name="delete").click()
    confirm_modal(ui_page, "cancel")             # cancelling keeps the model
    expect(ui_page.locator("strong", has_text="llama").first).to_be_visible()
    assert "llama" in _server_yaml(ui)["models"]
    model_card.get_by_role("button", name="delete").click()
    confirm_modal(ui_page, "delete")
    expect(ui_page.locator("strong", has_text="llama")).to_have_count(0)
    endpoint_card = ui_page.locator(".panel",
                                    has=ui_page.locator("strong", has_text="vllm")).first
    endpoint_card.get_by_role("button", name="delete").click()
    confirm_modal(ui_page, "delete")
    expect(ui_page.locator("strong", has_text="vllm")).to_have_count(0)
    cfg = _server_yaml(ui)
    assert "vllm" not in (cfg.get("endpoints") or {})
    assert "llama" not in (cfg.get("models") or {})   # deleting the last model may null the key


def test_an_endpoint_saved_with_no_context_window_takes_the_servers_default(ui, ui_page):
    """The add form came prefilled with 25000, and both endpoint forms sent `|| 25000` for a
    blank field — a copy of the server's DEFAULT_CONTEXT_TOKENS that would go on saving the old
    number after the default moved. A blank field is left out; the server fills in its own."""
    from rsched.config import DEFAULT_CONTEXT_TOKENS

    ui_page.goto(f"{ui.url}/#/settings?section=endpoints")
    add = ui_page.locator("details.panel", has_text="+ add endpoint")
    add.locator("summary").click()
    expect(add.get_by_label("Context window (tokens, fallback)")).to_have_value("")
    add.locator('input[placeholder="name (e.g. openrouter)"]').fill("blankctx")
    with ui_page.expect_request(lambda r: r.method == "POST"
                                and r.url.endswith("/api/settings/endpoints")) as sent:
        add.get_by_role("button", name="add endpoint", exact=True).click()
    assert "context_tokens" not in sent.value.post_data_json
    card = ui_page.locator(".panel", has=ui_page.locator("strong", has_text="blankctx")).first
    expect(card).to_be_visible()
    assert _server_yaml(ui)["endpoints"]["blankctx"]["context_tokens"] == DEFAULT_CONTEXT_TOKENS

    # the edit form shows the stored number; cleared, the save leaves it to the server again
    card.locator("summary", has_text="edit fields").click()
    ctx = card.get_by_label("Context window (tokens, fallback)")
    expect(ctx).to_have_value(str(DEFAULT_CONTEXT_TOKENS))
    ctx.fill("")
    with ui_page.expect_request(lambda r: r.method == "PUT"
                                and r.url.endswith("/api/settings/endpoints/blankctx")) as put:
        card.get_by_role("button", name="save changes").click()
    assert "context_tokens" not in put.value.post_data_json


def test_settings_grouped_layout(ui, ui_page):
    """The Settings page groups its sections under four headings with a sentence each, and every
    section keeps the anchor a link names it by."""
    ui_page.set_viewport_size({"width": 1600, "height": 1000})
    ui_page.goto(f"{ui.url}/#/settings")
    ui_page.wait_for_selector("#sec-endpoints")

    # the four cognitive-model group eyebrows are present, in order
    groups = ui_page.locator(".set-group .kicker")
    expect(groups).to_have_count(4)
    for i, label in enumerate(["Intelligence", "Connections", "Code", "This instance"]):
        expect(groups.nth(i)).to_have_text(label)

    # ONE explanation per section: one that explains itself inside its panel does not say it
    # again above the panel. Server is the one panel with
    # no intro of its own, so it is the one section that keeps a `desc`. `.set-desc` is the
    # shared class for an explanation at EITHER level — a panel's own intro wears it too, one
    # voice at one measure — so the section-level line is the <p> that follows a section heading.
    section_desc = ui_page.locator('h2[id^="sec-"] + p.set-desc')
    expect(section_desc).to_have_count(1)
    expect(ui_page.locator("#sec-server + p.set-desc")).to_contain_text("Runtime configuration")
    expect(ui_page.locator(".set-groupblurb").first).to_contain_text("reasoning")
    # …and nothing was lost: the panel that lost its desc still opens by saying what it is
    expect(ui_page.get_by_text("Model transports only")).to_be_visible()

    # the grouped nav labels mirror the groups (not one flat "section" label)
    expect(ui_page.locator(".settings-nav .lbl", has_text="Intelligence")).to_be_visible()
    expect(ui_page.locator(".settings-nav .lbl", has_text="This instance")).to_be_visible()

    # REGRESSION: the stable id + deep-link jump still work after the restructure
    ui_page.goto(f"{ui.url}/#/settings?section=notifications")
    expect(ui_page.locator("#sec-notifications")).to_be_in_viewport()


def test_a_failed_endpoints_read_leaves_the_rest_of_settings_standing(ui, ui_page):
    """Settings loads its sections in parallel, and panel.js `panelSection` paints a failed
    read INTO its own panel so one broken section cannot take the page down with it. The
    endpoints section was the one fill not built that way: its rejection reached settings/page.js's
    `await Promise.all(fills)`, and the router replaced the whole page — Secrets included, the
    section an operator repairing a broken endpoint needs — with "view failed to load"."""
    ui_page.route("**/api/settings/endpoints", lambda route: route.fulfill(
        status=500, json={"detail": "endpoints unreadable"}))
    ui_page.goto(f"{ui.url}/#/settings?section=secrets")
    expect(ui_page.locator("#sec-secrets")).to_be_visible()
    expect(ui_page.locator("#view")).to_contain_text("endpoints unreadable")
    expect(ui_page.locator("#view")).not_to_contain_text("view failed to load")
    expect(ui_page.locator('textarea[placeholder="value"]')).to_be_visible()
