"""A routine that reached its finish line has already stopped, and its card on the Decisions page is
where the operator retires it or keeps it going (views/decisions/goal-card.js)."""

from __future__ import annotations

import json
import re

from playwright.sync_api import expect

from rsched.core.paths import atomic_write_json

_PROVED = {"id": "g1", "text": "the application is submitted", "judge": "run", "date": "",
           "status": "met", "evidence": "submitted 2026-09-05, receipt filed",
           "met_run": "uir:20260905-080000", "disputed": ""}


def _queue_goal(ui, *, outcomes=None, until="", run_id="uir:20260827-030000",
                why="every outcome of its finish line is reached"):
    """The card's record: the finish line's outcomes, its end date and why it counts as reached."""
    pid = "pc-20260905-090000-bbbbbb"
    atomic_write_json(ui.routines / ".control" / "pending-creations" / f"{pid}.json", {
        "id": pid, "kind": "goal-reached", "routine": "uir", "run_id": run_id,
        "created_at": "2026-09-05T09:00:00+02:00",
        "summary": f"uir reached its finish line — {why}. It has stopped running; "
                   "retire it, or reopen the finish line to keep it going.",
        "fields": {"outcomes": [_PROVED] if outcomes is None else outcomes,
                   "until": until, "why": why}})


def test_the_finished_band_says_the_routine_has_already_stopped(ui, ui_page):
    """Neither button is what stopped it, and the evidence is open: it is the thing to read before
    agreeing that a job is over."""
    _queue_goal(ui)
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator("[data-goal]")
    expect(card).to_be_visible()
    expect(card).to_contain_text("reached its finish line")
    expect(card).to_contain_text("every outcome of its finish line is reached")
    # the mechanism, stated on the card: neither button is what stopped it
    expect(card).to_contain_text("it has already stopped running")
    expect(card.get_by_role("button", name="retire it")).to_be_visible()
    expect(card.get_by_role("button", name="not yet")).to_be_visible()
    # the EVIDENCE is open by default — this is the thing to read before agreeing a job is over
    outcome = card.locator('[data-goal-outcome="g1"]')
    expect(outcome).to_contain_text("the application is submitted")
    expect(outcome).to_contain_text("a run proved it")
    expect(outcome).to_contain_text("the run said: submitted 2026-09-05, receipt filed")
    expect(outcome.locator('a[href="#/run/uir:20260905-080000"]')).to_be_visible()


def test_not_yet_reopens_the_finish_line_and_the_routine_is_scheduled_again(ui, ui_page):
    """Retirement is derived from the finish-line document, so declining has to change THAT:
    dropping the card alone would leave the routine unscheduled with nothing left to act on."""
    line = ui.routine_dir("uir") / "state" / "finish-line.json"
    atomic_write_json(line, {"outcomes": [_PROVED], "until": ""})
    _queue_goal(ui)
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator("[data-goal]")).to_be_visible()

    ui_page.get_by_role("button", name="not yet").click()
    expect(ui_page.locator("#toast")).to_contain_text("finish line reopened (g1)")
    expect(ui_page.locator("[data-goal]")).to_have_count(0)

    stored = json.loads(line.read_text(encoding="utf-8"))
    assert stored["outcomes"][0]["status"] == "open"
    assert stored["outcomes"][0]["evidence"] == "submitted 2026-09-05, receipt filed"   # kept


def test_a_line_the_calendar_reached_is_changed_by_its_date_not_reopened(ui, ui_page):
    """Reopening changes nothing a date decides, so the card sends the reader to the setting where
    the date is moved."""
    _queue_goal(ui, outcomes=[], until="2026-01-31", why="its end date 2026-01-31 has passed",
                run_id="")
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator("[data-goal]")
    expect(card).to_contain_text("its end date 2026-01-31 has passed")
    expect(card).to_contain_text("no run involved")
    expect(card).to_contain_text("stop scheduling after 2026-01-31")
    expect(card.get_by_role("button", name="not yet")).to_have_count(0)
    card.locator("[data-goal-date]").click()
    ui_page.wait_for_url(re.compile(r"#/routine/uir\?section=goal$"))
    expect(ui_page.locator("#sec-goal")).to_be_in_viewport()
    expect(ui_page.locator("[data-finish-line]")).to_be_visible()


def test_a_disputed_outcome_reads_in_the_warning_colour(ui, ui_page):
    """A standing objection is the most important line of the card and must not read as plain ink.
    """
    _queue_goal(ui, outcomes=[{**_PROVED, "disputed": "no receipt in the transcript"}])
    ui_page.goto(f"{ui.url}/#/questions")
    note = ui_page.locator('[data-goal-outcome="g1"] .fl-disputed')
    expect(note).to_contain_text("no receipt in the transcript")
    probe = ui_page.evaluate("""() => { const p = document.createElement('span');
      p.style.color = 'var(--warn)'; document.body.append(p);
      const c = getComputedStyle(p).color; p.remove(); return c; }""")
    assert note.evaluate("e => getComputedStyle(e).color") == probe
