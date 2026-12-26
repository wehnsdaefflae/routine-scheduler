"""The routine page's GOAL: the finish line (a setting) and what a finished run delivers (the
recipe's `## Done when`, read-only).
"""

from __future__ import annotations

import json
import re

import pytest
from playwright.sync_api import expect

from rsched.core.paths import atomic_write_json
from ui_helpers import accept, until

CHANGED = re.compile(r"\bsf-changed\b")

DONE_WHEN = """

## Done when

- d1 · gather — every due source was read, or recorded as unreadable
- d2 — the ledger records what was decided and why
"""


def _finish_line(ui, slug="uir") -> dict:
    path = ui.routines / slug / "state" / "finish-line.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _section(page, anchor):
    panel = page.locator(f"#{anchor} + .panel")
    expect(panel).to_be_visible()
    return panel


def test_no_finish_line_says_what_one_would_do(ui, ui_page):
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    panel = _section(ui_page, "sec-goal")
    expect(panel.locator(".fl-empty")).to_contain_text(
        "This routine runs until you switch it off.")
    expect(panel.locator(".fl-empty")).to_contain_text(
        "a Decisions card asks you to confirm retiring it")


def test_an_outcome_the_run_proves_is_a_setting_like_any_other(ui, ui_page):
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    panel = _section(ui_page, "sec-goal")
    panel.locator('[data-add-outcome="run"]').click()
    row = panel.locator(".fl-row").first
    row.locator(".fl-text").fill("the grant application is submitted")
    expect(row.locator(".fl-judge")).to_have_value("run")
    # every outcome says what reaching it does, before anything is saved
    expect(row.locator(".fl-then")).to_contain_text("Reached when: a run proves it")
    expect(row.locator(".fl-then")).to_contain_text("Then: scheduling stops and you get a card.")
    expect(row.locator(".fl-then")).to_contain_text(
        "Until then: every run reports the remaining distance here.")
    expect(ui_page.locator('.sf-field[data-field="finish_line"]')).to_have_class(CHANGED)
    assert not _finish_line(ui)                                  # a draft until accepted

    accept(ui_page)
    until(lambda: _finish_line(ui).get("outcomes"), what="the accepted finish line")
    [outcome] = _finish_line(ui)["outcomes"]
    assert outcome["text"] == "the grant application is submitted"
    assert outcome["judge"] == "run" and outcome["status"] == "open"
    assert outcome["id"] == "g1"                                 # the server numbers it


def test_only_you_judge_an_outcome_of_yours_and_the_date_stops_it_either_way(ui, ui_page):
    atomic_write_json(ui.routines / "uir" / "state" / "finish-line.json", {
        "outcomes": [{"id": "g1", "text": "I am happy with the landing page", "judge": "you",
                      "status": "open"}], "until": ""})
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    panel = _section(ui_page, "sec-goal")
    row = panel.locator('.fl-row[data-outcome="g1"]')
    expect(row.locator(".fl-then")).to_contain_text("Reached when: you judge it reached")
    row.locator("[data-judge-reached]").click()
    expect(row.locator(".fl-reached")).to_have_text("you judged it reached")

    until_input = panel.locator("[data-until]")
    until_input.fill("2031-01-31")
    expect(panel.locator(".fl-until .fl-then")).to_contain_text(
        "scheduling stops whatever the outcomes say and you get a card")
    accept(ui_page)
    until(lambda: _finish_line(ui).get("until") == "2031-01-31", what="the end date")
    assert _finish_line(ui)["outcomes"][0]["status"] == "met"


def test_a_date_outcome_needs_its_date(ui, ui_page):
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    panel = _section(ui_page, "sec-goal")
    panel.locator('[data-add-outcome="date"]').click()
    row = panel.locator(".fl-row").first
    row.locator(".fl-text").fill("the submission deadline")
    expect(row.locator(".fl-problem")).to_have_text("a date outcome needs its date")
    row.locator(".fl-date").fill("2031-03-01")
    expect(row.locator(".fl-problem")).to_have_count(0)
    expect(row.locator(".fl-then")).to_contain_text("2031-03-01 arrives")
    expect(row.locator(".fl-then")).to_contain_text("the calendar decides")
    accept(ui_page)
    until(lambda: _finish_line(ui).get("outcomes"), what="the date outcome")
    assert _finish_line(ui)["outcomes"][0]["date"] == "2031-03-01"


def test_the_latest_distance_links_to_the_run_that_reported_it(ui, ui_page):
    ui.seed_run("uir", "20260714-070000", "finished", summary="done")
    atomic_write_json(ui.routines / "uir" / "state" / "finish-line.json", {
        "outcomes": [{"id": "g1", "text": "the grant application is submitted",
                      "judge": "run", "status": "open",
                      "distance": "two sections still missing their figures",
                      "distance_run": "uir:20260714-070000",
                      "distance_ts": "2026-07-14T07:10:00+00:00"}], "until": ""})
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    report = _section(ui_page, "sec-goal").locator('[data-distance="g1"]')
    expect(report).to_contain_text("two sections still missing their figures")
    expect(report.locator("a")).to_have_attribute("href", "#/run/uir:20260714-070000")


def test_what_a_finished_run_delivers_is_read_only_with_the_last_verdicts(ui, ui_page):
    main = ui.routines / "uir" / "main.md"
    main.write_text(main.read_text(encoding="utf-8").split("\n## Done when")[0] + DONE_WHEN,
                    encoding="utf-8")
    for ts, d1 in (("20260712-070000", "met: all read"), ("20260713-070000",
                                                          "unmet: the mailbox refused the login")):
        run = ui.seed_run("uir", ts, "finished", summary="done")
        status = json.loads((run / "status.json").read_text(encoding="utf-8"))
        status["accounting"] = [f"d1 {d1}", "d2 not due: nothing was decided"]
        atomic_write_json(run / "status.json", status)

    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    panel = _section(ui_page, "sec-done-when")
    d1 = panel.locator('.dw-row[data-done="d1"]')
    expect(d1).to_contain_text("every due source was read, or recorded as unreadable")
    expect(d1.locator(".dw-stage")).to_have_text("produced by stage gather")
    cells = d1.locator(".dw-cell")
    expect(cells).to_have_count(2)
    # oldest → newest: each mark opens its run; an unmet mark carries what remained
    expect(cells.nth(0)).to_have_class(re.compile(r"\bmet\b"))
    expect(cells.nth(1)).to_have_class(re.compile(r"\bunmet\b"))
    expect(cells.nth(1)).to_have_attribute("href", "#/run/uir:20260713-070000")
    expect(cells.nth(1)).to_have_attribute("title", re.compile("the mailbox refused the login"))
    expect(panel.locator('.dw-row[data-done="d2"] .dw-cell').nth(0)).to_have_class(
        re.compile(r"\bnot-due\b"))
    # read-only: the recipe owns it; the way to change it is named
    expect(panel.locator("input, textarea, select")).to_have_count(0)
    expect(panel.locator("[data-revise-recipe]")).to_have_attribute(
        "href", "#/run/uir:20260713-070000?revise=1")
    expect(panel).to_contain_text("Nothing here limits how much a run does.")
    expect(panel).to_contain_text("Things a run must never do live in Permissions, General "
                                  "rules and Reminders.")


def _seed_date_outcome(ui, date, slug="uir"):
    atomic_write_json(ui.routines / slug / "state" / "finish-line.json", {
        "outcomes": [{"id": "g1", "text": "the submission deadline", "judge": "date",
                      "date": date, "status": "open"}], "until": ""})


def _serve_day(page, day, slug="uir"):
    """Serve the REAL finish-line read with the scheduler's day set to `day`."""
    def patched(route):
        resp = route.fetch()
        body = resp.json()
        body["today"] = day
        route.fulfill(response=resp, json=body)

    page.route(f"**/api/routines/{slug}/finish-line", patched)


@pytest.mark.browser_context_args(timezone_id="Pacific/Kiritimati")
def test_a_date_outcome_is_judged_on_the_schedulers_day_not_the_viewers(ui, ui_page):
    """The scheduler judges a date outcome by ITS OWN local day (engine/finishline.today), so
    the payload carries that day and the editor uses it verbatim.
    """
    ui_page.clock.set_fixed_time("2026-07-15T12:00:00Z")
    _seed_date_outcome(ui, "2026-07-16")
    _serve_day(ui_page, "2026-07-15")                 # the scheduler is still on the 15th
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    panel = _section(ui_page, "sec-goal")
    row = panel.locator('.fl-row[data-outcome="g1"]')
    expect(row).to_have_count(1)                      # present before anything about it
    expect(row.locator(".fl-date")).to_have_value("2026-07-16")
    expect(row.locator(".fl-reached")).to_have_count(0)


@pytest.mark.browser_context_args(timezone_id="Pacific/Honolulu")
def test_a_date_outcome_the_schedulers_day_has_reached_says_so(ui, ui_page):
    """The other half, and the other direction: at UTC-10 the viewer's clock is still on the
    15th while the scheduler is on the 16th. The served day decides, so the editor says reached.
    """
    ui_page.clock.set_fixed_time("2026-07-16T06:00:00Z")
    _seed_date_outcome(ui, "2026-07-16")
    _serve_day(ui_page, "2026-07-16")
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    panel = _section(ui_page, "sec-goal")
    row = panel.locator('.fl-row[data-outcome="g1"]')
    expect(row).to_have_count(1)
    expect(row.locator(".fl-reached")).to_have_count(1)
    expect(row.locator(".fl-reached")).to_have_text("reached")
