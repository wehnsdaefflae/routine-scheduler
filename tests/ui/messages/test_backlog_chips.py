"""The Messages page's headline number says whom the open work waits on (views/messages/filters.js)."""

from __future__ import annotations

from playwright.sync_api import expect

from messages_page import open_messages, seed_record

REPORT = {
    "schema": 1, "run_id": "self-audit:20261018-010000",
    "generated": "2026-10-18T01:00:00+00:00",
    "since": {"commit": "abc1234f", "window": "1 run"},
    "summary": "two handed, one for you",
    "findings": [
        {"id": "F1", "severity": "problem", "status": "in_progress", "title": "Handed one",
         "detail": "", "owner": "scheduler-builder"},
        {"id": "F2", "severity": "problem", "status": "in_progress", "title": "Handed two",
         "detail": "", "owner": "scheduler-builder"}],
    "decisions": [{"id": "D1", "status": "open", "title": "Yours to pick", "detail": "",
                   "options": ["do it", "leave as-is"], "owner": "operator"}],
}

IN_TRANSIT = {"id": "R1", "ts": "2026-10-17T08:00:00+00:00", "routine": "self-audit",
              "run_id": "self-audit:20261017-080000", "title": "For the radar", "detail": "",
              "target": "radar"}

#: Addressed to a routine this instance does not hold: nobody can drain it.
UNROUTABLE = {"id": "R2", "ts": "2026-10-16T07:06:46+00:00", "routine": "steward-hub-maintainer",
              "run_id": "steward-hub-maintainer:20261016-045256", "detail": "",
              "title": "Nobody can drain this one", "target": "deleted-radar"}


def test_the_active_chip_says_whom_the_worklist_waits_on(ui, ui_page, make_routine):
    """What a routine will read next and what is addressed to nobody are counted apart, and each
    owner's chip narrows the list to theirs until it is pressed again."""
    make_routine(slug="radar")
    seed_record(ui, make_routine, report=REPORT, changelog="", rows=(IN_TRANSIT, UNROUTABLE))
    open_messages(ui, ui_page, "")
    bar = ui_page.locator(".filterbar")
    expect(bar.locator(".tag", has_text="active")).to_contain_text("active 3")
    expect(bar.locator(".tag", has_text="in transit")).to_have_text("in transit 1")
    expect(bar.locator(".tag", has_text="unroutable")).to_have_text("unroutable 1")
    expect(bar.locator(".tag", has_text="scheduler-builder")).to_have_text("scheduler-builder 2")

    bar.locator(".tag", has_text="you 1").click()
    expect(ui_page.locator("#ref-D1")).to_be_visible()
    expect(ui_page.locator("#ref-F1")).to_have_count(0)
    expect(ui_page.locator("#ref-R1")).to_have_count(0)
    assert "owner=operator" in ui_page.url

    bar.locator(".tag", has_text="you 1").click()
    expect(ui_page.locator("#ref-F1")).to_be_visible()
