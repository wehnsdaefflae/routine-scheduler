"""The models of a conversation's header: saving one role keeps the others, one the catalog lost
included, and a role that was only seeded from the main model goes on following it."""

import yaml
from playwright.sync_api import expect

from rsched.config.models import ModelConfig
from ui_helpers import start_conversation, until


def _two_models(ui, *names: str) -> None:
    """Add models the header can switch to; the harness ships one."""
    for n in names or ("m2",):
        ui.server_cfg.models[n] = ModelConfig(name=n, endpoint="dummy", model=n,
                                              context_tokens=400_000)


def _main_picker(page):
    return page.locator('.conv-model select[title="main model"]')


def _stored(path):
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _set_roles(conv, **roles):
    """Put a role map on the conversation, as the composer would have; returns its config file."""
    path = conv / "routine.yaml"
    raw = _stored(path)
    raw["models"] = {**(raw.get("models") or {}), **roles}
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return path


def _apply(page, slug):
    with page.expect_request(lambda r: r.method == "PATCH"
                             and r.url.endswith(f"/api/conversations/{slug}")) as sent:
        page.locator(".conv-model").get_by_role("button", name="apply").click()
    return sent.value.post_data_json["models"]


def test_a_chosen_tool_call_model_survives_a_chat_model_switch(ui, ui_page):
    """A role somebody chose is not the new main model's to overwrite."""
    _two_models(ui, "m2", "m3")
    slug, conv = start_conversation(ui, ui_page, "write some utils for me")
    path = _set_roles(conv, main="m", tool_call="m2")
    ui_page.reload()

    main = _main_picker(ui_page)
    expect(main).to_be_visible()
    main.select_option("m3")                      # switch the CHAT model somewhere ELSE

    models = _apply(ui_page, slug)
    assert models["main"] == "m3"
    assert models["tool_call"] == "m2"            # unchanged: the chosen role, not the new main
    until(lambda: _stored(path).get("models", {}).get("tool_call") == "m2",
          what="the saved tool-call role")


def test_a_seeded_tool_call_model_still_follows_main(ui, ui_page):
    """The composer seeds the tool role with the main model. Frozen at that, a conversation would
    keep its first model for tool calls."""
    _two_models(ui)
    slug, conv = start_conversation(ui, ui_page, "answer a few questions")
    path = _set_roles(conv, main="m", tool_call="m")   # equal => seeded, not chosen
    ui_page.reload()

    _main_picker(ui_page).select_option("m2")
    models = _apply(ui_page, slug)
    assert models["main"] == "m2"
    assert models["tool_call"] == "m2"                 # follows main, as the composer does
    until(lambda: _stored(path).get("models", {}).get("main") == "m2",
          what="the saved chat role")


def test_clearing_main_keeps_a_chosen_tool_call_model(ui, ui_page):
    """A blank main model means the system default, which is no reason to drop another role."""
    _two_models(ui)
    slug, conv = start_conversation(ui, ui_page, "keep the tool role")
    path = _set_roles(conv, main="m", tool_call="m2")
    ui_page.reload()

    _main_picker(ui_page).select_option("")
    models = _apply(ui_page, slug)
    assert "main" not in models                        # cleared to the system default
    assert models["tool_call"] == "m2"                 # the chosen role stays
    until(lambda: _stored(path).get("models", {}).get("tool_call") == "m2",
          what="the kept tool-call role")


def test_a_model_the_catalog_lost_is_shown_and_survives_an_apply(ui, ui_page):
    """The stored name stays selected, marked as not in the catalog: shown as the default, the next
    save of anything on the line would drop it."""
    _two_models(ui, "m2")
    _slug, conv = start_conversation(ui, ui_page, "keep the chosen model")
    path = _set_roles(conv, main="m2", tool_call="m", uncensored="m2")
    ui.server_cfg.models.pop("m2")
    ui_page.reload()

    expect(_main_picker(ui_page)).to_have_value("m2")
    expect(_main_picker(ui_page).locator("option:checked")).to_have_text(
        "m2 — not in the catalog")
    ui_page.locator('.conv-model select[title="main reasoning effort"]').select_option("high")
    ui_page.locator(".conv-model").get_by_role("button", name="apply").click()
    until(lambda: _stored(path).get("efforts", {}).get("main") == "high",
          what="the saved effort")
    assert _stored(path)["models"] == {**_stored(path)["models"], "main": "m2",
                                       "uncensored": "m2"}


def test_another_role_is_switched_beside_a_model_the_catalog_lost(ui, ui_page):
    """The server judges only the role that changed, so a lost model blocks no other one."""
    _two_models(ui, "m2", "m3")
    slug, conv = start_conversation(ui, ui_page, "give it a supervisor")
    path = _set_roles(conv, main="m2", tool_call="m2", uncensored="m2")
    ui.server_cfg.models.pop("m2")
    ui_page.reload()
    ui_page.locator('.conv-model select[title^="supervisor model"]').select_option("m3")
    assert _apply(ui_page, slug)["supervisor"] == "m3"
    until(lambda: _stored(path)["models"].get("supervisor") == "m3", what="the new supervisor")
    assert _stored(path)["models"]["main"] == _stored(path)["models"]["tool_call"] == "m2"


def test_a_line_applied_twice_saves_the_second_choice(ui, ui_page):
    """A pick is judged against the last save and not against the page's opening."""
    _two_models(ui, "m2")
    slug, conv = start_conversation(ui, ui_page, "switch there and back")
    path = _set_roles(conv, main="m", tool_call="m")
    ui_page.reload()
    _main_picker(ui_page).select_option("m2")
    assert _apply(ui_page, slug)["main"] == "m2"
    until(lambda: _stored(path)["models"].get("main") == "m2", what="the first save")
    expect(ui_page.locator(".conv-model").get_by_role("button", name="apply")).to_be_hidden()
    _main_picker(ui_page).select_option("m")
    assert _apply(ui_page, slug)["main"] == "m"
    until(lambda: _stored(path)["models"].get("main") == "m", what="the second save")
