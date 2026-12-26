"""The activity feed on the Messages page (views/messages/activity-feed.js): every run across every
routine, read only once it is opened, one load at a time, and without a read of the decision list."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import expect

from rsched.core.paths import append_jsonl
from rsched.scheduling import scheduleproj
from ui_helpers import held_requests, round_trip, until, watch_requests

RUNS = re.compile(r"/api/runs\?limit=300")     # the feed's own window, asked for by nothing else
POLL_MS = 4100                                  # past one round of the feed's poll


def _ts(minutes_ago: int) -> str:
    """A run's timestamp inside the feed's default window of seven days."""
    return (datetime.now(UTC) - timedelta(minutes=minutes_ago)).strftime("%Y%m%d-%H%M%S")


LIVE = _ts(2)
DONE = _ts(5)


def _open_feed(ui, page):
    """The Messages page with the feed open and its first load on the page."""
    page.goto(f"{ui.url}/#/messages")
    panel = page.locator("details.activity-panel")
    panel.locator("summary").click()
    expect(panel.locator(".logrow").first).to_be_visible()
    return panel


def test_the_panels_stand_on_the_messages_page_alone(ui, ui_page):
    """The feed and the hook activity are two readings of the instance on one page, and the
    Routines page, whose subject is the routines, has neither."""
    ui.seed_run("uir", DONE, "finished", summary="all done")
    scheduleproj.record_armed(ui.routines, {
        "id": "so-live", "fire_at": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
        "reason": "re-check the seat", "requested_by": "ui",
        "created": datetime.now(UTC).isoformat()}, "uir")
    ui_page.goto(f"{ui.url}/#/routines")
    expect(ui_page.locator("table.list")).to_be_visible()
    expect(ui_page.locator(".activity-panel, .hookact-panel, .hookact-fire")).to_have_count(0)

    ui_page.goto(f"{ui.url}/#/messages")
    expect(ui_page.locator("details.activity-panel > summary")).to_contain_text(
        "activity — every run across every routine")
    expect(ui_page.locator("details.hookact-panel")).to_contain_text("re-check the seat")


def test_the_feed_reads_nothing_until_it_is_opened(ui, ui_page):
    """It polls three endpoints, which a reader of the messages does not pay for."""
    ui.seed_run("uir", DONE, "finished", summary="all done")
    ui_page.clock.install()
    loads = watch_requests(ui_page, RUNS)
    ui_page.goto(f"{ui.url}/#/messages")
    panel = ui_page.locator("details.activity-panel")
    expect(panel.locator("summary")).to_be_visible()
    expect(panel).not_to_have_attribute("open", "")
    ui_page.clock.run_for(POLL_MS)
    round_trip(ui_page)
    assert not loads, loads

    panel.locator("summary").click()
    expect(panel.locator(".logbar")).to_be_visible()
    expect(panel.locator(".feed")).to_contain_text("uir")
    assert loads


def test_the_feed_never_reads_the_decision_list_itself(ui, ui_page):
    """One module reads that endpoint for every surface (data/questions-store.js), so a round of
    the feed's poll takes the list it has."""
    ui.seed_run("uir", LIVE, "running")
    ui_page.clock.install()
    _open_feed(ui, ui_page)
    round_trip(ui_page)
    questions = watch_requests(ui_page, re.compile(r"/api/questions$"))
    with ui_page.expect_response(RUNS):
        ui_page.clock.run_for(POLL_MS)
    round_trip(ui_page)
    assert not questions, questions


def test_a_snoozed_decision_is_not_counted_as_open(ui, ui_page):
    """The header badge and the Decisions page let it wait in silence, and the feed's tile counts
    as they do."""
    ui.seed_run("uir", DONE, "finished", summary="done")
    ui.seed_question("uir", "q-open", "Which colour?")
    ui.seed_question("uir", "q-later", "Which font?",
                     extra={"snoozed_until": "2099-01-01T00:00:00+00:00"})
    panel = _open_feed(ui, ui_page)
    tile = panel.locator(".stat", has=ui_page.locator(".l", has_text="open decisions"))
    expect(tile.locator(".v")).to_have_text("1")


def test_one_load_is_out_at_a_time(ui, ui_page):
    """While a slow daemon owes one load, the next round of the poll waits for it: otherwise every
    round would add a batch of requests."""
    ui.seed_run("uir", LIVE, "running")
    ui_page.clock.install()
    _open_feed(ui, ui_page)
    with held_requests(ui_page, RUNS) as held:
        ui_page.clock.run_for(POLL_MS)
        until(lambda: held, what="the next round's load", page=ui_page)
        ui_page.clock.run_for(2 * POLL_MS)
        round_trip(ui_page)
        assert len(held) == 1, f"{len(held)} loads out at once"


@pytest.mark.parametrize(("events", "drawn"), [
    ([{"type": "error", "payload": {"where": "loop", "message": "one failure"}}], ".ev.error"),
    ([], ".empty")], ids=["events", "no-events"])
def test_a_row_reopened_during_its_read_shows_its_transcript_once(ui, ui_page, events, drawn):
    """The first read belongs to a transcript that was folded away again: its answer must not land
    in the one opened since, nor may the note that stands for an empty one."""
    run_dir = ui.seed_run("uir", DONE, "finished", summary="done")
    (run_dir / "transcript.jsonl").write_text(
        "".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
    panel = _open_feed(ui, ui_page)
    head = panel.locator(".logrow .rowhead").first
    transcript = re.compile(rf"/api/runs/uir:{DONE}/transcript$")
    with held_requests(ui_page, transcript) as held:
        head.click()
        until(lambda: len(held) == 1, what="the first read", page=ui_page)
        head.click()
        head.click()
        until(lambda: len(held) == 2, what="the second read", page=ui_page)
    shown = panel.locator(".logbody").first.locator(drawn)
    expect(shown).not_to_have_count(0)
    round_trip(ui_page)
    expect(shown).to_have_count(1)


def test_a_bug_reported_from_a_feed_row_names_its_run(ui, ui_page):
    """A turn number alone belongs to every run of the routine."""
    run_dir = ui.seed_run("uir", DONE, "finished", summary="done")
    append_jsonl(run_dir / "transcript.jsonl",
                 {"type": "assistant_action", "turn": 1,
                  "payload": {"kind": "util", "name": "fs-ops", "say": "hi"}})
    panel = _open_feed(ui, ui_page)
    panel.locator(".logrow .rowhead").first.click()
    row = panel.locator('.turn[data-turn="1"]')
    row.hover()
    row.locator("> .row-bug").click()
    expect(ui_page.locator(".modal-overlay .bug-box")).to_have_value(
        re.compile(rf"run uir:{DONE}, turn 1"))
