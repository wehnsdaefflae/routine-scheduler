"""Reasoning EFFORT as a setting of its own, in a browser."""


from playwright.sync_api import expect

from ui_helpers import (
    accept,
    configure,
    stored_config,
    unfold,
    until,
)


def _levels(select) -> list[str]:
    return [o.get_attribute("value") for o in select.locator("option").all()]


def test_the_routine_page_offers_each_role_an_effort_beside_its_model(ui, ui_page):
    configure(ui, models={"main": "m"})
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    unfold(ui_page)
    main = ui_page.locator('select[data-effort-role="main"]')
    expect(main).to_be_visible()
    assert _levels(main) == ["", "low", "medium", "high", "xhigh", "max"]
    expect(main.locator("option").first).to_have_text("effort: provider default")
    # `supervisor` is the fourth chat role: it has a model picker and an effort picker
    # like the others, and the page says what an unset one falls back to — in the model
    # picker's own blank option, which is where the other roles say it too
    # (tests/ui/routine/settings/test_role_blank_defaults.py pins every role's wording).
    for role in ("tool_call", "uncensored", "supervisor"):
        expect(ui_page.locator(f'select[data-effort-role="{role}"]')).to_be_visible()
    expect(ui_page.get_by_text("an escalation-ladder rung's overseer")).to_be_visible()
    expect(ui_page.locator('select[data-model-role="supervisor"] option[value=""]')
           ).to_have_text("— main (m) —")


def test_an_effort_is_accepted_into_efforts_and_leaves_the_models_alone(ui, ui_page):
    configure(ui, models={"main": "m"})
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    unfold(ui_page)
    ui_page.locator('select[data-effort-role="main"]').select_option("xhigh")
    ui_page.locator('select[data-effort-role="tool_call"]').select_option("low")
    with ui_page.expect_request(lambda r: r.method == "POST"
                                and r.url.endswith("/api/routines/uir/settings")) as sent:
        accept(ui_page)
    changes = sent.value.post_data_json["changes"]
    assert changes["efforts"] == {"main": "xhigh", "tool_call": "low"}
    assert "models" not in changes                       # no catalog row was needed or touched
    until(lambda: stored_config(ui).get("efforts") == {"main": "xhigh", "tool_call": "low"},
          what="the accepted efforts")
    assert stored_config(ui)["models"] == {"main": "m"}
    # and a reload shows what was kept
    ui_page.reload()
    unfold(ui_page)
    expect(ui_page.locator('select[data-effort-role="main"]')).to_have_value("xhigh")


def test_a_cleared_effort_returns_the_role_to_the_provider_default(ui, ui_page):
    configure(ui, models={"main": "m"}, efforts={"main": "high"})
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    unfold(ui_page)
    picker = ui_page.locator('select[data-effort-role="main"]')
    expect(picker).to_have_value("high")
    picker.select_option("")
    accept(ui_page)
    until(lambda: not stored_config(ui).get("efforts"), what="the cleared effort")


def test_a_retired_effort_in_the_file_is_named_and_the_row_reads_the_default(ui, ui_page):
    """The server drops a level it no longer lists and names the role at the head of the page; its
    row then shows what the role really runs at, never a blank."""
    configure(ui, models={"main": "m"}, efforts={"main": "ultra"})
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    unfold(ui_page)
    expect(ui_page.locator(".panel.err")).to_contain_text("efforts.main: 'ultra' — expected a chat role")
    picker = ui_page.locator('select[data-effort-role="main"]')
    expect(picker.locator("option:checked")).to_have_text("effort: provider default")


def test_an_effort_the_server_does_not_list_stays_selected_and_marked(ui, ui_page):
    """A served level outside the list is shown as unknown: a blank control would hide it."""
    def unlisted(route):
        response = route.fetch()
        body = response.json()
        body["fields"]["efforts"] = {"main": "ultra"}
        route.fulfill(response=response, json=body)

    configure(ui, models={"main": "m"})
    ui_page.route("**/api/routines/uir/settings", unlisted)
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    unfold(ui_page)
    picker = ui_page.locator('select[data-effort-role="main"]')
    expect(picker.locator("option:checked")).to_have_text("ultra (unknown)")


def test_the_settings_name_the_llm_util_and_where_jobs_are_shown(ui, ui_page):
    """The llm call is a util, and a routine's jobs are listed on the Activity tab: the copy
    beside the settings names both as they are."""
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    unfold(ui_page)
    expect(ui_page.get_by_text("the llm util", exact=True)).to_be_visible()
    expect(ui_page.locator("#sec-permissions + .panel")).to_contain_text(
        "the list shows under Jobs on the Activity tab")
