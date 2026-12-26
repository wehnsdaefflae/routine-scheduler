"""What a run's page says it was asked and what came of it: its own accounting, the brief it was
started with, and the way to revise its recipe."""

from __future__ import annotations

import json
import re

from playwright.sync_api import expect

from rsched.core.paths import atomic_write_json

DONE_WHEN = """

## Done when

- d1 · gather — every due source was read, or recorded as unreadable
- d2 — the ledger records what was decided and why
"""


def test_a_runs_page_shows_that_runs_own_accounting(ui, ui_page):
    """The run rail's goal section is THIS run's accounting, labelled with the lines it
    answered for. (Needs the run detail to carry the status's `accounting` list.)"""
    main = ui.routines / "uir" / "main.md"
    main.write_text(main.read_text(encoding="utf-8").split("\n## Done when")[0] + DONE_WHEN,
                    encoding="utf-8")
    run = ui.seed_run("uir", "20260713-070000", "finished", summary="done")
    status = json.loads((run / "status.json").read_text(encoding="utf-8"))
    status["accounting"] = ["d1 unmet: the mailbox refused the login",
                            "d2 met: the ledger has the decision"]
    atomic_write_json(run / "status.json", status)

    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/run/uir:20260713-070000")
    acct = ui_page.locator("[data-run-accounting]")
    d1 = acct.locator('[data-acct="d1"]')
    expect(d1).to_contain_text("every due source was read, or recorded as unreadable")
    expect(d1).to_contain_text("unmet")
    expect(d1.locator(".acct-note")).to_have_text("the mailbox refused the login")
    expect(acct.locator('[data-acct="d2"]')).to_have_class(re.compile(r"\bv-met\b"))
    caps = ui_page.locator(".run-rail .rail-cap")
    # `scripts` is last because it is added once its read has answered; the fixture routine carries
    # `scripts/outcome.py`. A routine with no scripts/ gains no caption: test_rail_sections.py.
    expect(caps).to_have_text(["artifacts", "files", "phases", "children", "goal", "scripts"])


def test_a_run_started_with_a_brief_says_so_and_accounts_for_it(ui, ui_page):
    """The brief is the run's goal b1 and a mid-run request its b2 (engine/goals/goals.py): the rail
    labels every goal line from the run's own status, under one caption."""
    from rsched.engine.goals import goals

    run = ui.seed_run("uir", "20260714-070000", "finished", summary="done")
    status = json.loads((run / "status.json").read_text(encoding="utf-8"))
    status["brief"] = "check only the new grant call"
    status["goals"] = [*goals.seed("check only the new grant call"),
                       goals.blank("b2", "the funder is told the new date", "tell the funder",
                                   source="person", heard=1, turn=4)]
    status["accounting"] = ["b1 met: the new call is read and filed",
                            "b2 unmet: their mailbox bounced"]
    atomic_write_json(run / "status.json", status)
    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/run/uir:20260714-070000")
    expect(ui_page.locator("[data-run-brief]")).to_contain_text("check only the new grant call")
    b1 = ui_page.locator('[data-run-accounting] [data-acct="b1"]')
    expect(b1).to_contain_text("check only the new grant call")
    expect(b1.locator(".acct-note")).to_have_text("the new call is read and filed")
    b2 = ui_page.locator('[data-run-accounting] [data-acct="b2"]')
    expect(b2).to_contain_text("the funder is told the new date")
    expect(b2).to_have_class(re.compile(r"\bv-unmet\b"))
    expect(ui_page.locator("[data-run-accounting] .acct-cap")).to_have_text(
        ["what was asked of this run"])


def test_revise_recipe_lands_on_the_runs_message_box_ready_to_edit_the_recipe(ui, ui_page):
    ui.seed_run("uir", "20260713-070000", "finished", summary="done")
    ui_page.goto(f"{ui.url}/#/run/uir:20260713-070000?revise=1")
    box = ui_page.locator(".composer textarea")
    expect(box).to_be_focused()
    expect(box).to_have_attribute("placeholder", re.compile("may edit the routine's recipe"))
