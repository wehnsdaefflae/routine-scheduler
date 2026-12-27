"""The claim screen on the routine page: the switch, and the measurement that says whether it does
anything now."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from rsched.config.decisions import DecisionEndpointConfig, DecisionModelConfig
from rsched.core.paths import append_jsonl
from rsched.measures.decision_shadow import MIN_PAIRS, SHADOW_FILE, WINDOW
from ui_helpers import accept, bus_event, configure, stored_config, unfold, until

MEASUREMENT = re.compile(r"/api/routines/uir/claim-screen$")


@pytest.fixture
def decisions(ui):
    ui.server_cfg.decision_endpoints = {
        "jev": DecisionEndpointConfig(name="jev", protocol="systemone")}
    ui.server_cfg.decision_models = {
        "jev": DecisionModelConfig(name="jev", endpoint="jev", model="jev-latest")}
    ui.server_cfg.decision_model = "jev"


def _pairs(ui, *agreements: bool) -> None:
    append_jsonl(ui.routine_dir("uir").parent / ".control" / SHADOW_FILE,
                 *({"site": "finish", "routine": "uir", "agree": a} for a in agreements))


def _open(ui, page):
    page.goto(f"{ui.url}/#/routine/uir")
    unfold(page)
    return page.locator("[data-claim-screen]")


@pytest.mark.usefixtures("decisions")
def test_switching_it_on_writes_the_key_and_the_line_says_it_is_in_effect(ui, ui_page):
    _pairs(ui, *[True] * MIN_PAIRS)
    line = _open(ui, ui_page)
    box = ui_page.locator("input[data-screen-claims]")
    expect(box).not_to_be_checked()
    expect(line.locator(".chip")).to_have_text("off")
    expect(line).to_contain_text(f"{MIN_PAIRS} of {MIN_PAIRS} claims agree")
    box.check()
    expect(line.locator(".chip")).to_have_text("off")        # the draft is not in effect yet
    with ui_page.expect_request(lambda r: r.method == "POST"
                                and r.url.endswith("/api/routines/uir/settings")) as sent:
        accept(ui_page)
    assert sent.value.post_data_json["changes"] == {"screen_claims": True}
    until(lambda: stored_config(ui).get("screen_claims") is True, what="the accepted switch")
    expect(line.locator(".chip.ok")).to_have_text("in effect")


@pytest.mark.usefixtures("decisions")
@pytest.mark.parametrize(("pairs", "says"), [
    ([True] * 8, f"8 of {MIN_PAIRS} needed"),
    ([True] * (WINDOW - 1) + [False], f"1 of {WINDOW} disagreed")],
    ids=["too-few", "disagreed"])
def test_a_setting_the_measurement_does_not_admit_never_reads_as_on(ui, ui_page, pairs, says):
    configure(ui, screen_claims=True)
    _pairs(ui, *pairs)
    line = _open(ui, ui_page)
    expect(ui_page.locator("input[data-screen-claims]")).to_be_checked()
    expect(line.locator(".chip.paused")).to_have_text("on, not in effect")
    expect(line).to_contain_text(f"{says} — the prose judge runs")


def test_without_a_decision_model_it_says_so(ui, ui_page):
    configure(ui, screen_claims=True)
    _pairs(ui, *[True] * MIN_PAIRS)
    line = _open(ui, ui_page)
    expect(line.locator(".chip")).to_have_text("on, not in effect")
    expect(line).to_contain_text("no decision model is configured")


@pytest.mark.usefixtures("decisions")
def test_a_finished_run_brings_the_measurement_up_to_date(ui, ui_page):
    configure(ui, screen_claims=True)
    _pairs(ui, *[True] * MIN_PAIRS)
    line = _open(ui, ui_page)
    expect(line.locator(".chip")).to_have_text("in effect")
    _pairs(ui, False)
    bus_event(ui_page, "run_finished", run_id="uir:20261227-120000")
    expect(line).to_contain_text(f"1 of {MIN_PAIRS + 1} disagreed")


def test_a_failed_read_is_no_measurement(ui, ui_page):
    ui_page.route(MEASUREMENT, lambda route: route.abort())
    expect(_open(ui, ui_page)).to_have_text("the measurement could not be loaded")
