"""The banners above the Messages list for work that left the ledger without becoming an open item
anywhere (readmodels/items/lost_work.py): no filter below them could show it."""

from __future__ import annotations

from playwright.sync_api import expect

from helpers import seed_reports
from messages_page import open_messages
from rsched.core.paths import read_jsonl
from ui_helpers import seed_report


def _seed(ui, make_routine, rows):
    """A real self-audit routine and the report stream the banner reads."""
    make_routine(slug="self-audit")
    seed_reports(ui.routines, rows)


def test_an_undelivered_report_can_be_discarded(ui, ui_page, make_routine):
    """It was written to the stream without an inbox message, so no run will ever read it:
    discarding records it as retracted, and it leaves the banner."""
    make_routine(slug="routine-improver")
    _seed(ui, make_routine, [
        {"id": "R2", "ts": "2026-09-04T10:00:00+02:00", "routine": "operator",
         "target": "routine-improver", "title": "batch-appended, never delivered"}])
    open_messages(ui, ui_page)
    expect(ui_page.locator(".q-group-head", has_text="addressed, never delivered")).to_be_visible()
    discard = ui_page.locator("button", has_text="discard")
    expect(discard).to_have_count(1)
    discard.click()

    expect(ui_page.locator("button", has_text="discard")).to_have_count(0)
    expect(ui_page.locator(".q-group-head", has_text="addressed, never delivered")).to_have_count(0)
    rows = read_jsonl(ui.routines / ".control" / "reports.jsonl")
    assert any(r.get("id") == "R2" and r.get("event") == "retracted" for r in rows)


def test_the_banner_says_which_undelivered_targets_are_still_on_the_instance(
        ui, ui_page, make_routine):
    """A report to a routine that exists could still be delivered, one to a routine that does not
    never can, and the banner says which."""
    make_routine(slug="routine-improver")
    _seed(ui, make_routine, [
        {"id": "R2", "ts": "2026-09-04T10:00:00+02:00", "routine": "operator",
         "target": "routine-improver", "title": "never delivered to routine-improver"},
        {"id": "R3", "ts": "2026-09-04T11:00:00+02:00", "routine": "operator",
         "target": "grants-radar", "title": "never delivered to grants-radar"}])
    open_messages(ui, ui_page)
    expect(ui_page.locator(".q-group-head", has_text="addressed, never delivered")).to_be_visible()
    installed = ui_page.locator(".card", has_text="never delivered to routine-improver")
    expect(installed).to_contain_text("whose inbox holds no message for it")
    gone = ui_page.locator(".card", has_text="never delivered to grants-radar")
    expect(gone).to_contain_text("which is not a routine on this instance")


def test_the_banner_shows_a_row_a_settled_reports_prose_claimed_to_close(
        ui, ui_page, make_routine):
    """A report that says in its words that it closes a row, without settling it, leaves the row
    open while its author believes it closed. The banner quotes the claim and names the owner, the
    only one who can settle the row."""
    make_routine(slug="scheduler-improvement-research")
    _seed(ui, make_routine, [
        {"id": "R2313", "ts": "2026-10-07T18:10:00+02:00", "routine": "c-20261007-150942",
         "target": "scheduler-improvement-research", "detail": "Two findings, filed together.",
         "title": "create_routine cannot REVISE an existing routine"},
        {"id": "R2313", "event": "delivered", "ts": "2026-10-10T09:00:00+02:00",
         "run_id": "x:20261010-010003"},
        {"id": "R2886", "ts": "2026-10-24T03:03:10+02:00", "closes": True, "answers": "R2743",
         "routine": "scheduler-improvement-research", "target": "self-audit",
         "title": "R2313 settled: finding 1 is answered by D198 and parked",
         "detail": "Closing R2313. Both halves disposed of, so nothing should be re-derived."}])
    open_messages(ui, ui_page)
    expect(ui_page.locator(".q-group-head",
                           has_text="claimed closed in prose, still open")).to_be_visible()
    card = ui_page.locator(".card", has_text="create_routine cannot REVISE an existing routine")
    expect(card).to_contain_text("R2886")                       # the report that claimed it
    expect(card).to_contain_text("scheduler-improvement-research")   # who can still settle it
    # both its texts claim the row, and the title is the one a reader is weighing
    expect(card).to_contain_text("claimed by R2886: “R2313 settled: finding 1 is answered")


def test_a_designs_order_no_row_records_is_bannered(ui, ui_page, make_routine, tmp_path,
                                                     monkeypatch):
    """A decided design that no finding or decision quotes is work outside every count. The designs
    file is the test's own, because the repository's may hold no entry."""
    designs = tmp_path / "designs.md"
    designs.write_text("# Designs\n\n## Widgets learn to fold (decided 2026-11-05)\n\nBuild it.\n",
                       encoding="utf-8")
    monkeypatch.setattr("rsched.readmodels.items.lost_work.designs_path", lambda _repo: designs)
    _seed(ui, make_routine, [])
    seed_report(ui.routines, {
        "schema": 1, "run_id": "self-audit:x", "generated": "2026-11-05T00:00:00+00:00",
        "since": {}, "summary": "", "findings": [],
        "decisions": [{"id": "D1", "title": "unrelated", "detail": "", "status": "open",
                       "options": ["a", "b"]}]})
    open_messages(ui, ui_page)
    expect(ui_page.locator(".q-group-head", has_text="decided, never recorded")).to_be_visible()
