"""What a BLANK model role means, said once per role and said correctly."""

from playwright.sync_api import expect

from rsched.config.models import ModelConfig
from ui_helpers import configure


def _open_models(page) -> None:
    page.wait_for_selector(".rgroup-head")
    page.evaluate("() => { for (const d of document.querySelectorAll('details.rgroup')) "
                  "if (d.dataset.group === 'Models') d.open = true; }")


def _blank(page, role):
    return page.locator(f'select[data-model-role="{role}"] option[value=""]')


def test_each_role_states_the_default_its_own_resolver_applies(ui, ui_page):
    """The fixture's system model is `m`; the routine names none of the four roles."""
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    _open_models(ui_page)

    # main and tool_call DO fall back to the server's system model (for_model_chain)
    expect(_blank(ui_page, "main")).to_have_text("— system default (m) —")
    expect(_blank(ui_page, "tool_call")).to_have_text("— system default (m) —")
    # uncensored never falls back to the system model — with no fleet default, referral off
    expect(_blank(ui_page, "uncensored")).to_have_text("— off · a refusal is not referred —")
    # supervisor falls back to MAIN (D164), which here is itself unset and so reads onward
    expect(_blank(ui_page, "supervisor")).to_have_text("— main (m) —")

    # and the row no longer says it twice: the description carries no second default
    row = ui_page.locator('select[data-model-role="supervisor"]').locator("xpath=..")
    assert "blank = main" not in row.inner_text()


def test_the_tool_calls_blank_names_the_fleet_default_once_the_instance_sets_one(ui, ui_page):
    """D230: `tool_call` stopped sharing `main`'s default. While the instance names no
    `system_tool_call_model` the row must read exactly as before (the test above pins that);
    once it does, the row has to say THAT model, because it is what the engine resolves the
    role to — `config.base.role_default_model`.
    """
    first = ui.server_cfg.models["m"]
    ui.server_cfg.models["cheap"] = ModelConfig(name="cheap", endpoint=first.endpoint,
                                                model="vendor/cheap")
    ui.server_cfg.system_tool_call_model = "cheap"
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    _open_models(ui_page)

    expect(_blank(ui_page, "tool_call")).to_have_text("— tool-call default (cheap) —")
    # ...and it is the TOOL-CALL role alone: main still reads the system model, and the
    # supervisor still follows main (D164), not the new default
    expect(_blank(ui_page, "main")).to_have_text("— system default (m) —")
    expect(_blank(ui_page, "supervisor")).to_have_text("— main (m) —")


def test_the_supervisors_blank_names_the_routines_own_main(ui, ui_page):
    configure(ui, models={"main": "m"})
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    _open_models(ui_page)
    expect(_blank(ui_page, "supervisor")).to_have_text("— main (m) —")


def test_changing_main_repaints_the_supervisors_blank_before_any_accept(ui, ui_page):
    """fieldBlock does not rebuild a control on its own edit, so the label has to repaint
    itself — otherwise it keeps naming the model main had when the row was drawn."""
    first = ui.server_cfg.models["m"]
    ui.server_cfg.models["other"] = ModelConfig(name="other", endpoint=first.endpoint,
                                                model=first.model)
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    _open_models(ui_page)
    expect(_blank(ui_page, "supervisor")).to_have_text("— main (m) —")

    ui_page.locator('select[data-model-role="main"]').select_option("other")
    expect(_blank(ui_page, "supervisor")).to_have_text("— main (other) —")
    # the roles that do NOT depend on main are untouched by that edit
    expect(_blank(ui_page, "tool_call")).to_have_text("— system default (m) —")
    expect(_blank(ui_page, "uncensored")).to_have_text("— off · a refusal is not referred —")


def test_the_uncensoreds_blank_names_the_fleet_default_and_off_stays_offered(ui, ui_page):
    """Once the instance names `system_uncensored_model` an unset role resolves to it
    (`config.base.uncensored_model`), so the blank says THAT model and `off` becomes a choice."""
    first = ui.server_cfg.models["m"]
    ui.server_cfg.models["free"] = ModelConfig(name="free", endpoint=first.endpoint,
                                               model="vendor/free-uncensored")
    ui.server_cfg.system_uncensored_model = "free"
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    _open_models(ui_page)

    expect(_blank(ui_page, "uncensored")).to_have_text("— uncensored default (free) —")
    off = ui_page.locator('select[data-model-role="uncensored"] option[value="off"]')
    expect(off).to_have_text("off · a refusal is not referred")
    expect(_blank(ui_page, "main")).to_have_text("— system default (m) —")


def test_a_stored_off_is_shown_where_the_instance_names_no_uncensored_model(ui, ui_page):
    """A routine may hold `off` from when the instance named a model. The row shows it: with no
    option to match, the control would read blank."""
    configure(ui, models={"main": "m", "uncensored": "off"})
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    _open_models(ui_page)
    row = ui_page.locator('select[data-model-role="uncensored"]')
    expect(row.locator("option:checked")).to_have_text("off · a refusal is not referred")
