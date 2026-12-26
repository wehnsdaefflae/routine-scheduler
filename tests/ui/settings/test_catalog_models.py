"""A catalog model's own card: what it falls back to, when to use it, and what its fields say."""

from __future__ import annotations

import yaml
from playwright.sync_api import expect

from settings_page import add_models, edit_model, open_settings_section, saved

ADVICE = "cheap and blunt - fine for a long gate wait, never for a judgement"
NOTE = "when to use (for a run choosing a model)"


def _save(page, model, name: str = "primary") -> None:
    model.get_by_role("button", name="save changes", exact=True).click()
    expect(page.locator("#toast")).to_contain_text(f"{name}: updated")


def test_fallbacks_are_picked_from_the_catalog_and_tried_in_that_order(ui, ui_page):
    """Picked and not typed, so a name that does not exist cannot be entered, and the model itself
    is not among them. The order of picking is the order of trying, and one can be taken out."""
    add_models(ui, ui_page, "primary", "backup", "spare")
    open_settings_section(ui, ui_page, "endpoints")
    model = edit_model(ui_page, "primary")
    picker = model.get_by_label("add a fallback model", exact=True)
    offered = picker.locator("option").all_inner_texts()
    assert {"backup", "spare"} <= set(offered) and "primary" not in offered, offered
    picker.select_option("spare")
    picker.select_option("backup")
    _save(ui_page, model)
    assert saved(ui).models["primary"].fallbacks == ["spare", "backup"]
    ui_page.reload()
    expect(ui_page.get_by_title("failover step").first).to_contain_text("1. spare")

    model = edit_model(ui_page, "primary")
    model.get_by_title("remove spare", exact=True).click()
    _save(ui_page, model)
    assert saved(ui).models["primary"].fallbacks == ["backup"]


def test_the_advice_on_when_to_use_a_model_is_written_and_cleared(ui, ui_page):
    """A run that picks a model reads this line. Without one the field says what it is for, and
    cleared it is unset: an empty line would stand in every listing of the catalog."""
    add_models(ui, ui_page, "primary")
    open_settings_section(ui, ui_page, "endpoints")
    model = edit_model(ui_page, "primary")
    field = model.get_by_label(NOTE, exact=True)
    expect(field).to_have_value("")
    assert "when to use this model" in (field.get_attribute("placeholder") or "")
    field.fill(ADVICE)
    _save(ui_page, model)
    assert saved(ui).models["primary"].note == ADVICE
    ui_page.reload()
    model = edit_model(ui_page, "primary")
    expect(field).to_have_value(ADVICE)
    field.fill("")
    _save(ui_page, model)
    assert saved(ui).models["primary"].note == ""


def test_the_temperature_says_what_it_costs_and_effort_is_not_a_field_here(ui, ui_page):
    """Some models refuse a sampling parameter, and the retry without it doubles the requests, turn
    by turn; what steers them is the effort, which is chosen per role and never on the catalog's
    entry."""
    add_models(ui, ui_page, "primary")
    open_settings_section(ui, ui_page, "endpoints")
    model = edit_model(ui_page, "primary")
    hint = model.locator("label.field", has_text="temperature").locator(".hint")
    expect(hint).to_be_visible()
    expect(hint).to_contain_text("steered with the role's effort")
    new = ui_page.locator("details.panel", has_text="+ add model")
    new.locator("summary").click()
    for form in (model, new):
        fields = form.locator("label.field > span:not(.hint)").all_inner_texts()
        names = [name.lower() for name in fields]
        assert "model id" in names and "effort" not in names, names


def test_a_save_that_lands_with_problems_says_so(ui, ui_page):
    """Every save reads the whole file again, so it can meet a mistake of somebody's hand in another
    line. The change is stored, and the person who saved it is the one to hear of the other."""
    open_settings_section(ui, ui_page, "endpoints")
    model = ui_page.locator(".panel", has_text="dummy / m").last
    expect(model).to_be_visible()
    path = ui.tmp / "config.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    path.write_text(yaml.safe_dump({**config, "compaction_model": "ghost"}), encoding="utf-8")
    model.locator("summary", has_text="edit fields").click()
    model.get_by_role("button", name="save changes").click()
    toast = ui_page.locator("#toast")
    expect(toast).to_contain_text("m: updated — but the config now reports:")
    expect(toast).to_contain_text("compaction_model: 'ghost' is not a catalog model")
    expect(toast).to_have_class("err")
