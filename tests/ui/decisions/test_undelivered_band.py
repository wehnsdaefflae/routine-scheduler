"""An answer that no run will ever read is the operator's again: the row waits in the Undelivered
band and in the badge until he settles it himself or starts the run that reads it."""

from __future__ import annotations

from playwright.sync_api import expect

from ui_helpers import answer_waiting, configure, stored_config

QUESTION = "How often should the sweep run?"


def _undelivered(ui) -> None:
    """Answered, while the routine has no clock and the run that asked is over."""
    configure(ui, schedule={**stored_config(ui)["schedule"], "cron": ""})
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-undelivered", QUESTION, asked="20260714-070000")
    answer_waiting(ui, "q-undelivered", "weekly")


def test_an_undelivered_answer_waits_and_settles_without_a_run(ui, ui_page):
    """The row says that no run is coming and why, and settling it archives the answer without
    starting one."""
    _undelivered(ui)
    ui_page.goto(f"{ui.url}/#/questions")
    head = ui_page.locator(".q-group-head", has_text="Undelivered")
    expect(head).to_contain_text("you answered, but no run will ever read it")
    card = ui_page.locator(".question-item", has_text=QUESTION)
    expect(card).to_contain_text("no run will read this")
    expect(card).to_contain_text("no schedule, lane or trigger")
    expect(ui_page.locator("#q-badge")).to_have_text("1")

    card.locator("button", has_text="settle without a run").click()
    expect(head).to_have_count(0)
    expect(ui_page.locator("#q-badge")).not_to_have_text("1")
    assert ui.runner.fired == []
    record = ui.routine_dir("uir") / "questions" / "answered" / "q-undelivered.json"
    assert record.is_file()


def test_deliver_now_starts_one_manual_run(ui, ui_page):
    """The other way out: one run, started by this click, reads the answer."""
    _undelivered(ui)
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item", has_text=QUESTION)
    card.locator("button", has_text="deliver now").click()
    expect(ui_page.locator("#toast")).to_contain_text("a run reads it now")
    assert ui.runner.fired == [("uir", "manual")]


def test_the_band_is_counted_and_filterable(ui, ui_page):
    """Every row of the band is answered, so a count of open questions alone would leave its chip at
    zero and dead while the band says it waits."""
    _undelivered(ui)
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".q-group-head", has_text="Undelivered")).to_have_count(1)
    ui_page.get_by_label("Filter and sort decisions").click()
    chip = ui_page.get_by_role("button", name="Undelivered 1")
    expect(chip).to_be_enabled()
    expect(ui_page.get_by_role("button", name="All 1")).to_be_visible()
    chip.click()
    expect(ui_page.locator(".question-item", has_text=QUESTION)).to_have_count(1)
