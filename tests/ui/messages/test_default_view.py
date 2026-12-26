"""What the Messages page opens on: the routines' own unread summaries, with the maintenance record
one chip away, and something to read even where the self-audit routine never wrote a report."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from messages_page import open_messages, seed_record
from rsched.core.paths import read_json

SUMMARY_TS = "20260905-080000"
SUMMARY_CARD = f'[id="ref-uir:{SUMMARY_TS}"]'


def test_the_page_opens_on_the_summaries(ui, ui_page, make_routine):
    """They are what the routines told the reader, and the record of defects is a producer's view.
    The sweep that marks all of them read is offered only while they are what is listed."""
    seed_record(ui, make_routine)
    ui.seed_run("uir", SUMMARY_TS, "finished", summary="the report is published")
    open_messages(ui, ui_page, "")
    expect(ui_page.locator(SUMMARY_CARD)).to_be_visible()
    expect(ui_page.locator("#ref-D1")).to_have_count(0)
    expect(ui_page.locator(".filterbar .tag.on", has_text="summaries")).to_be_visible()
    expect(ui_page.get_by_role("button", name="✓ mark all read")).to_be_visible()

    ui_page.locator(".filterbar .tag", has_text="decisions").click()
    expect(ui_page.locator("#ref-D1")).to_be_visible()
    expect(ui_page.get_by_role("button", name="✓ mark all read")).to_have_count(0)


def test_a_summary_marked_read_leaves_the_unread_list(ui, ui_page, make_routine):
    """It is remembered by the server, for every browser of the reader."""
    seed_record(ui, make_routine)
    ui.seed_run("uir", SUMMARY_TS, "finished", summary="the report is published")
    open_messages(ui, ui_page, "")
    card = ui_page.locator(SUMMARY_CARD)
    expect(card).to_contain_text("unread")
    card.get_by_role("button", name="✓ read").click()
    expect(card).to_have_count(0)
    assert read_json(ui.routines / ".control" / "summary-read.json")["uir"] == f"uir:{SUMMARY_TS}"


def test_the_record_opens_on_what_is_still_to_be_done(ui, ui_page, make_routine):
    """Of the maintenance items, only the open ones; clearing the filters asks for everything, and
    the address keeps that."""
    seed_record(ui, make_routine)
    open_messages(ui, ui_page, "?type=all")
    expect(ui_page.locator("#ref-D1")).to_be_visible()
    expect(ui_page.locator("#ref-R1")).to_have_count(0)                # addressed
    expect(ui_page.locator("#ref-F1")).to_have_count(0)                # unknown
    expect(ui_page.locator(".filterbar .tag.on", has_text="active")).to_be_visible()
    ui_page.locator(".filterbar .btn", has_text="clear").click()
    expect(ui_page.locator("#ref-R1")).to_be_visible()
    expect(ui_page).to_have_url(re.compile(r"status=all"))


def test_without_a_report_the_other_items_are_still_listed(ui, ui_page, make_routine):
    """The changelog and the report stream hold items of their own."""
    seed_record(ui, make_routine, report=None)
    open_messages(ui, ui_page)
    expect(ui_page.locator("#ref-R1")).to_be_visible()
    expect(ui_page.locator("#ref-F7")).to_be_visible()


def test_without_the_self_audit_routine_the_summaries_are_still_listed(ui, ui_page):
    """Its absence is a note in the header, never the whole page."""
    ui.seed_run("uir", SUMMARY_TS, "finished", summary="the digest went out")
    open_messages(ui, ui_page)
    expect(ui_page.locator(".empty .t", has_text="isn't set up yet")).to_be_visible()
    expect(ui_page.locator(SUMMARY_CARD)).to_be_visible()


def test_a_self_audit_that_never_ran_says_where_a_message_to_it_is_written(
        ui, ui_page, make_routine):
    """This page has no composer, so its empty header must not point at one."""
    make_routine(slug="self-audit")
    open_messages(ui, ui_page, "")
    expect(ui_page.locator(".empty", has_text="Never ran")).to_contain_text(
        "queue a message on its page")
