"""Reasoning EFFORT as a setting of its own, in a browser."""

import json
import re

import yaml
from playwright.sync_api import expect

from ui_helpers import (
    RUN_MENU,
    accept,
    configure,
    open_menu,
    start_conversation,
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
    # `supervisor` (D164) is the fourth chat role: it has a model picker and an effort picker
    # like the others, and the page says what an unset one falls back to — in the model
    # picker's own blank option since D164-tail, which is where the other roles say it too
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


def test_the_composer_sends_efforts_with_the_new_conversation(ui, ui_page):
    ui_page.goto(f"{ui.url}/#/conversations")
    ui_page.wait_for_selector(".conv-setup", state="attached")
    ui_page.evaluate("() => { document.querySelector('.conv-setup').open = true; }")
    ui_page.locator('.conv-setup select[data-effort-role="main"]').select_option("high")
    ui_page.locator(".conv-new textarea").fill("think hard about this")
    with ui_page.expect_request(lambda r: r.method == "POST"
                                and r.url.endswith("/api/conversations")) as sent:
        ui_page.get_by_role("button", name="start conversation").click()
    body = sent.value.post_data or ""
    assert re.search(r'name="efforts"\r\n\r\n(\{[^}]*\})', body), body
    efforts = json.loads(re.search(r'name="efforts"\r\n\r\n(\{[^}]*\})', body).group(1))
    assert efforts == {"main": "high"}
    ui_page.wait_for_url("**/conversations/**")
    slug = ui_page.url.rsplit("/", 1)[-1]
    saved = yaml.safe_load((ui.conversations / slug / "routine.yaml").read_text(encoding="utf-8"))
    assert saved["efforts"] == {"main": "high"}


def test_the_conversation_header_changes_effort_without_a_model_change(ui, ui_page):
    slug, conv = start_conversation(ui, ui_page, "a conversation to raise the effort of")
    picker = ui_page.locator('.conv-model select[title="main reasoning effort"]')
    expect(picker).to_be_visible()
    picker.select_option("max")
    with ui_page.expect_request(lambda r: r.method == "PATCH"
                                and r.url.endswith(f"/api/conversations/{slug}")) as sent:
        ui_page.locator(".conv-model").get_by_role("button", name="apply").click()
    assert sent.value.post_data_json["efforts"] == {"main": "max"}
    until(lambda: yaml.safe_load((conv / "routine.yaml").read_text()).get("efforts")
          == {"main": "max"}, what="the saved conversation effort")


def test_a_header_save_carries_the_roles_it_did_not_change(ui, ui_page):
    """The server replaces the role maps whole, so a save that changed one effort must send every
    stored role again: the supervisor's, and a tool-call model and effort of its own."""
    slug, conv = start_conversation(ui, ui_page, "a conversation with roles of its own")
    path = conv / "routine.yaml"
    until(path.exists, what="the conversation's config", page=ui_page)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw |= {"models": {"tool_call": "m", "supervisor": "m"}, "efforts": {"tool_call": "low"}}
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    ui_page.reload()
    line = ui_page.locator(".conv-model")
    expect(line.locator('select[title*="supervisor"]')).to_have_value("m")
    line.locator('select[title="main reasoning effort"]').select_option("max")
    with ui_page.expect_request(lambda r: r.method == "PATCH"
                                and r.url.endswith(f"/api/conversations/{slug}")) as sent:
        line.get_by_role("button", name="apply").click()
    assert sent.value.post_data_json == {
        "models": {"tool_call": "m", "supervisor": "m"},
        "efforts": {"main": "max", "tool_call": "low"}}


def test_a_live_run_is_switched_to_another_effort_not_another_model(ui, ui_page):
    ui.seed_run("uir", "20261014-120000", "running")
    ui_page.goto(f"{ui.url}/#/run/uir:20261014-120000")
    open_menu(ui_page, RUN_MENU)       # the switch rides the run's ⋯ menu
    ui_page.locator(".more-pop details", has_text="switch model / effort").locator("summary").click()
    picker = ui_page.locator('select[data-effort-role="main"]')
    expect(picker).to_be_visible()
    expect(picker.locator("option").first).to_have_text("effort: keep")
    picker.select_option("high")
    with ui_page.expect_request(lambda r: r.method == "POST"
                                and r.url.endswith("/api/runs/uir:20261014-120000/model")) as sent:
        ui_page.get_by_role("button", name="switch", exact=True).click()
    assert sent.value.post_data_json["effort"] == "high"
