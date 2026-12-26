"""The rail's two counts say what waits on a PERSON, on every page: open decisions, and blocks only
the operator can clear. What the system clears by itself, or what is merely unfinished, lights
neither."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest
from playwright.sync_api import expect

from rsched.core.paths import append_jsonl
from ui_helpers import answer_waiting

PATCH = {"config_patch": {"budgets": {"max_turns": 600}}}
PROOF = {"proof": {"a: ship it": {"predicate": "release_names_item", "state": "in_progress",
                                  "reads": "state/shipped.jsonl", "category": "routine_act"}}}


def _health_event(ui, event: str, detail: str, **row) -> None:
    append_jsonl(ui.routines / ".control" / "health-events.jsonl",
                 {"ts": datetime.now(UTC).isoformat(), "event": event, "routine": "",
                  "run_id": "", "detail": detail, **row})


def test_a_block_only_a_person_can_clear_is_counted_and_says_what_to_do(ui, ui_page):
    """A stale backup reaches every page as a count, whose words are the server's own sentence on
    what to do about it."""
    _health_event(ui, "backup_stale", "no completed snapshot for 4 days")
    ui_page.goto(f"{ui.url}/#/routines")
    badge = ui_page.locator("#blocked-badge")
    expect(badge).to_have_text("1")
    expect(badge).to_have_attribute("title", re.compile("journalctl"))


@pytest.mark.parametrize("blocked", [False, True], ids=["nothing", "a-run-will-clear-it"])
def test_the_block_count_is_dark_when_no_person_is_needed(ui, ui_page, blocked):
    """A commit that did not land is taken by a later one. A count of what the system clears by
    itself would never be dark, and the element stays so that a count can appear without a
    reload."""
    if blocked:
        _health_event(ui, "commit_failed", "a commit into a versioned repo did not land",
                      routine="uir", run_id="uir:20260715-100000")
    with ui_page.expect_response("**/api/health/blocked"):
        ui_page.goto(f"{ui.url}/#/routines")
    badge = ui_page.locator("#blocked-badge")
    expect(badge).to_have_count(1)
    expect(badge).to_be_hidden()


#: A decision's state -> does the rail count it. `answer` is what the operator's answer file holds
#: beside the words; None is a question nobody has answered.
DECISIONS = {
    "open": ({}, None, True),
    "answered, its change not applied": (PATCH, {"config_patch_applied": False}, True),
    "answered, its change applied": (PATCH, {"config_patch_applied": True}, False),
    "answered, its change dismissed": (
        PATCH, {"config_patch_applied": False, "config_patch_dismissed": True}, False),
    "answered, its work not yet proven": (PROOF, {}, False),
}


@pytest.mark.parametrize("state", DECISIONS)
def test_the_decision_count_holds_what_is_still_owed(ui, ui_page, state):
    """An answer does not settle a decision whose change never landed: the reader has to come back
    to it, so it counts (D322). Work that is merely unproven is shown on the Decisions page and not
    here, and a dismissed change is over, or the count could never reach zero."""
    record, answer, counts = DECISIONS[state]
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-badge", "Raise the turn budget to 600?", extra=record)
    if answer is not None:
        answer_waiting(ui, "q-badge", "a: ship it", **answer)
    with ui_page.expect_response("**/api/questions"):
        ui_page.goto(f"{ui.url}/#/routines")
    badge = ui_page.locator("#q-badge")
    if counts:
        expect(badge).to_have_text("1")
        expect(badge).to_have_attribute("title", "1 waiting on you")
    else:
        expect(ui_page.locator("table.list")).to_be_visible()
        expect(badge).to_have_count(1)
        expect(badge).to_be_hidden()
