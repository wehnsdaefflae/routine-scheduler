"""A run that died on its model is given another one from its own page."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from ui_helpers import (
    RUN_MENU,
    open_menu,
)

RUN = "20261105-010000"


def test_a_finished_run_still_offers_the_model_switch(ui, ui_page):
    """The control is reachable, and the API accepts it — the two halves of the same fix."""
    run_dir = ui.seed_run("uitms", RUN, "finished", summary="died on its model")
    ui_page.goto(f"{ui.url}/#/run/uitms:{RUN}")
    open_menu(ui_page, RUN_MENU)       # the switch rides the run's ⋯ menu

    switch = ui_page.locator(".more-pop details", has_text="switch model / effort")
    expect(switch).to_be_visible()
    # the resume control is there too: the two belong together — re-point, then resume
    expect(ui_page.locator("button", has_text="resume run")).to_be_visible()

    switch.locator("summary").click()
    sel = switch.locator('select[aria-label="main model"]')
    expect(sel).to_be_visible()
    name = sel.locator("option").first.inner_text()
    sel.select_option(name)
    switch.locator("button", has_text="switch").click()

    # the toast must not promise a turn that will never come
    expect(ui_page.locator(".toast, #toast")).to_contain_text("resume")
    # …and the switch is really on disk, where the resumed leg's first boundary reads it
    ctrl = json.loads((run_dir / "control.json").read_text(encoding="utf-8"))
    assert ctrl["switch_model"]["main"] == name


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
