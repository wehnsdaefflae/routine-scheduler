"""The model choices that hold for the whole instance: each saves its model with its effort, shows
what is stored, and can be put back."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from settings_page import add_models, open_settings_section, saved

LEVELS = ["provider default", "low", "medium", "high", "xhigh", "max"]


@pytest.mark.parametrize(("which", "button", "model_field", "effort_field", "unset"), [
    ("Context compaction", "save compaction model", "compaction_model", "compaction_effort",
     "compaction model → Automatic"),
    ("Fleet uncensored", "save uncensored model", "system_uncensored_model",
     "system_uncensored_effort", "fleet uncensored model → none")],
    ids=["compaction", "uncensored"])
def test_a_choice_is_saved_with_its_effort_and_cleared_with_it(
        ui, ui_page, which, button, model_field, effort_field, unset):
    """Both reach the file the daemon loads and are shown after a reload. An effort belongs to a
    chosen model, so it goes when the model does."""
    add_models(ui, ui_page, "thinker")
    open_settings_section(ui, ui_page, "endpoints")
    model = ui_page.get_by_label(f"{which} model", exact=True)
    effort = ui_page.get_by_label(f"{which} effort", exact=True)
    save = ui_page.get_by_role("button", name=button, exact=True)
    toast = ui_page.locator("#toast")
    expect(model).to_have_value("")
    model.select_option("thinker")
    effort.select_option("max")
    save.click()
    expect(toast).to_contain_text("model → thinker")
    assert (getattr(saved(ui), model_field), getattr(saved(ui), effort_field)) == (
        "thinker", "max")
    ui_page.reload()
    expect(model).to_have_value("thinker")
    expect(effort).to_have_value("max")

    model.select_option("")
    save.click()
    expect(toast).to_contain_text(unset)
    assert (getattr(saved(ui), model_field), getattr(saved(ui), effort_field)) == ("", "")


def test_the_automatic_compaction_model_has_no_effort_to_set(ui, ui_page):
    """There is nothing for it to belong to until a model is named."""
    add_models(ui, ui_page, "thinker")
    open_settings_section(ui, ui_page, "endpoints")
    effort = ui_page.get_by_label("Context compaction effort", exact=True)
    expect(effort.locator("option")).to_have_text(LEVELS)
    expect(effort).to_be_disabled()
    ui_page.get_by_label("Context compaction model", exact=True).select_option("thinker")
    expect(effort).to_be_enabled()


def test_the_system_models_effort_is_set_and_cleared_alone(ui, ui_page):
    """The levels are the daemon's own, and none of them means the provider's default."""
    open_settings_section(ui, ui_page, "endpoints")
    effort = ui_page.get_by_label("System model effort", exact=True)
    save = ui_page.locator("div.row", has=effort).locator("button.primary")
    toast = ui_page.locator("#toast")
    expect(effort.locator("option")).to_have_text(LEVELS)
    expect(effort).to_have_value("")
    effort.select_option("xhigh")
    save.click()
    expect(toast).to_contain_text("effort xhigh")
    assert saved(ui).system_effort == "xhigh"
    ui_page.reload()
    expect(effort).to_have_value("xhigh")
    effort.select_option("")
    save.click()
    expect(toast).to_contain_text("system model →")
    assert saved(ui).system_effort == ""


def test_a_model_the_catalog_lacks_stays_selected_and_marked(ui, ui_page):
    """A blank picker would let the next save, of the effort alone, drop the stored name."""
    ui.server_cfg.system_tool_call_model = "ghost"
    open_settings_section(ui, ui_page, "endpoints")
    picker = ui_page.get_by_label("Fleet tool-call model", exact=True)
    expect(picker).to_have_value("ghost")
    expect(picker.locator("option:checked")).to_have_text("ghost (unavailable)")
