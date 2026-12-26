"""The rail's BRANCHES section: a row for each relative with its state, where it was forked and
whether it handed back, fed by the one lineage read the page makes, and only where there is a
family."""

from __future__ import annotations

import json
import re

import pytest
from playwright.sync_api import expect

from conversation_page import HEADER, seed_transcript
from ui_helpers import bus_event, round_trip, watch_requests

TS = "20261124-140000"
LINEAGE = re.compile(r"/lineage$")


def _conversation(ui, slug: str, *, title: str, parent: dict | None = None) -> None:
    """One conversation on disk with a finished run, so the list gives it a state."""
    d = ui.conversations / slug
    d.mkdir(parents=True, exist_ok=True)
    cfg = {"slug": slug, "name": title, "workflow": "converse"}
    if parent:
        cfg["parent"] = parent
    (d / "routine.yaml").write_text(json.dumps(cfg), encoding="utf-8")
    seed_transcript(d, [HEADER], ts=TS, summary="done")


@pytest.fixture
def family(ui):
    """A parent with one branch."""
    _conversation(ui, "c-parent", title="The parent")
    _conversation(ui, "c-branch", title="A branch",
                  parent={"slug": "c-parent", "turn": 2, "forked": "20261124-140500"})
    return ui


def test_a_conversation_with_a_branch_shows_it_in_the_rail_with_its_state(family, ui_page):
    """A branch that works is told from one long finished without opening it, and the row says at
    which turn it was forked."""
    ui_page.goto(f"{family.url}/#/conversations/c-parent")
    expect(ui_page.locator('[data-rail="branches"]')).to_have_count(1)
    row = ui_page.locator('.branch-row[data-branch="c-branch"]')
    expect(row).to_have_count(1)
    expect(row.locator(".branch-name")).to_have_text("A branch")
    expect(row.locator(".branch-name")).to_have_attribute("href", "#/conversations/c-branch")
    expect(row).to_contain_text("finished")
    expect(row).to_contain_text("at turn 2")
    expect(row.locator(".branch-role")).to_have_text("branch")


def test_a_branch_shows_the_parent_it_came_from(family, ui_page):
    """Both directions: the way back is offered as readily as the way down."""
    ui_page.goto(f"{family.url}/#/conversations/c-branch")
    row = ui_page.locator('.branch-row[data-branch="c-parent"]')
    expect(row).to_have_count(1)
    expect(row.locator(".branch-role")).to_have_text("from")
    expect(row.locator(".branch-name")).to_have_text("The parent")
    expect(row).to_contain_text("finished")


def test_a_handed_back_branch_says_so(family, ui_page):
    """A branch that delivered is done with, which a reader must not have to open it to learn."""
    inbox = family.conversations / "c-parent" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / "msg-branch-c-branch-20261124-150000.json").write_text(
        json.dumps({"text": "what it concluded", "via": "branch"}), encoding="utf-8")
    ui_page.goto(f"{family.url}/#/conversations/c-parent")
    row = ui_page.locator('.branch-row[data-branch="c-branch"]')
    expect(row).to_contain_text("handed back")


def test_a_conversation_with_no_family_shows_nothing_and_asks_nothing(ui, ui_page):
    """Most conversations have none, and the lineage route reads every conversation's config to
    answer: the page asks it only when the list it already has names a relative."""
    _conversation(ui, "c-alone", title="Alone")
    asked = watch_requests(ui_page, LINEAGE)
    ui_page.goto(f"{ui.url}/#/conversations/c-alone")
    ui_page.wait_for_selector(".conv-head")
    expect(ui_page.locator('.conv-item[href$="/c-alone"]')).to_be_visible()   # the list is read
    round_trip(ui_page)
    expect(ui_page.locator('.conv-view .rail-cap[data-rail="branches"]')).to_be_hidden()
    expect(ui_page.locator(".branch-row")).to_have_count(0)
    assert asked == [], f"a conversation with no family called /lineage: {asked}"


def test_the_section_is_fed_by_one_lineage_read_and_not_a_second_fetch(family, ui_page):
    """The header and the section share one read."""
    reads = watch_requests(ui_page, LINEAGE)
    ui_page.goto(f"{family.url}/#/conversations/c-parent")
    expect(ui_page.locator('.branch-row[data-branch="c-branch"]')).to_have_count(1)
    assert len(reads) == 1, f"the lineage was read {len(reads)} times for one view: {reads}"


def test_a_branch_that_starts_working_says_so_without_a_reload(family, ui_page):
    """The row follows the relative's own runs: its run event asks for the lineage again, and the
    event of any other run asks for nothing."""
    ui_page.goto(f"{family.url}/#/conversations/c-parent")
    row = ui_page.locator('.branch-row[data-branch="c-branch"]')
    expect(row).to_contain_text("finished")
    status = family.conversations / "c-branch" / "runs" / TS / "status.json"
    status.write_text(json.dumps({"state": "waiting_user", "turn": 2}), encoding="utf-8")
    reads = watch_requests(ui_page, LINEAGE)
    bus_event(ui_page, "run_started", run_id=f"uir:{TS}")
    round_trip(ui_page)
    assert reads == []
    bus_event(ui_page, "run_started", run_id=f"c-branch:{TS}")
    expect(row).not_to_contain_text("finished")
    assert len(reads) == 1, reads
