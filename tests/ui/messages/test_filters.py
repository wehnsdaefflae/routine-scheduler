"""The Messages page's filter bar (views/messages/filters.js): each chip narrows the list, and its
number is the number of rows it yields, counted over the unfiltered record."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from messages_page import BUG, open_messages, seed_record
from ui_helpers import held_requests, round_trip, until

#: A REPLY between routines: it exists because R1 does, and asks for nothing new.
REPLY = {"id": "R2", "ts": "2026-07-17T08:00:00+00:00", "routine": "scheduler-builder",
         "run_id": "scheduler-builder:20260717-070000", "target": "uir",
         "title": "The util is fixed and shipped", "detail": "Shipped as 0.1.0.",
         "answers": "R1", "closes": True}


def test_a_filter_narrows_the_list_and_the_counts_stay_whole(ui, ui_page, make_routine):
    """A chip counted over the filtered list would show only what the filter already shows. The
    search reads the prose too, an item's changelog lines included."""
    seed_record(ui, make_routine)
    open_messages(ui, ui_page)
    ui_page.locator(".filterbar .tag", has_text="reports").click()
    expect(ui_page.locator("#ref-R1")).to_be_visible()
    expect(ui_page.locator("#ref-F1")).to_have_count(0)
    expect(ui_page.locator(".filterbar .tag", has_text="findings")).to_contain_text("2")
    expect(ui_page).to_have_url(re.compile(r"type=report"))

    ui_page.locator(".filterbar .btn", has_text="clear").click()
    expect(ui_page.locator("#ref-F1")).to_be_visible()

    ui_page.locator(".filterbar input[type=search]").fill("older thing")
    expect(ui_page.locator("#ref-F7")).to_be_visible()
    expect(ui_page.locator("#ref-F1")).to_have_count(0)


def test_the_purpose_chips_separate_raised_issues_from_talk_between_routines(
        ui, ui_page, make_routine):
    """The `reports` chip spans a problem somebody raised and the reply that says it is dealt with.
    These two chips part them, and each yields exactly the rows it counts."""
    seed_record(ui, make_routine, rows=(BUG, REPLY))
    open_messages(ui, ui_page)
    expect(ui_page.locator(".filterbar .tag", has_text="reports")).to_contain_text("2")

    issues = ui_page.locator(".filterbar .tag", has_text="issues")
    exchange = ui_page.locator(".filterbar .tag", has_text="exchange")
    # the reply is the only exchange row; F1, D1, F7 and R1 are all things somebody raised
    expect(exchange).to_contain_text("1")

    exchange.click()
    expect(ui_page).to_have_url(re.compile(r"purpose=exchange"))
    expect(ui_page.locator("#ref-R2")).to_be_visible()
    expect(ui_page.locator("#ref-R1")).to_have_count(0)
    expect(ui_page.locator("#ref-F1")).to_have_count(0)

    issues.click()
    expect(ui_page).to_have_url(re.compile(r"purpose=issue"))
    expect(ui_page.locator("#ref-R1")).to_be_visible()
    expect(ui_page.locator("#ref-F1")).to_be_visible()
    expect(ui_page.locator("#ref-R2")).to_have_count(0)

    ui_page.locator(".filterbar .btn", has_text="clear").click()
    expect(ui_page.locator("#ref-R2")).to_be_visible()
    expect(ui_page.locator("#ref-F1")).to_be_visible()


def test_the_active_chip_counts_unread_summaries_apart(ui, ui_page, make_routine):
    """Items somebody must act on and summaries nobody has read are two things: every finished run
    adds one of the second, so their sum could never reach zero by work."""
    seed_record(ui, make_routine)
    ui.seed_run("self-audit", "20260915-120000", "finished", summary="what this run did")
    open_messages(ui, ui_page)
    chip = ui_page.locator(".filterbar .tag", has_text="active")
    expect(chip).to_contain_text("unread 1")
    expect(chip).not_to_contain_text("active 0")


def test_a_reload_leaves_the_search_box_its_focus(ui, ui_page, make_routine):
    """Each reload redraws the bar around the box while a word is still being typed: without the
    focus, the rest of the word is lost."""
    seed_record(ui, make_routine)
    open_messages(ui, ui_page)
    search = ui_page.locator(".filterbar input[type=search]")
    search.press_sequentially("older")
    expect(ui_page.locator("#ref-F1")).to_have_count(0)          # the reload has landed
    expect(ui_page.locator("#ref-F7")).to_be_visible()
    expect(search).to_be_focused()
    ui_page.keyboard.type(" thing")
    expect(search).to_have_value("older thing")


def test_a_slow_answer_to_an_older_filter_never_replaces_the_newer_list(ui, ui_page, make_routine):
    """Every chip starts a read and they answer in their own time: only the newest one paints, or
    the list would show another filter than the one that is lit."""
    seed_record(ui, make_routine)
    open_messages(ui, ui_page)
    with held_requests(ui_page, re.compile(r"/api/items\?.*type=report")) as held:
        ui_page.locator(".filterbar .tag", has_text="reports").click()
        until(lambda: held, what="the older filter's read", page=ui_page)
        ui_page.locator(".filterbar .tag", has_text="findings").click()
        expect(ui_page.locator("#ref-R1")).to_have_count(0)
        expect(ui_page.locator("#ref-F1")).to_be_visible()
    round_trip(ui_page)
    expect(ui_page.locator("#ref-F1")).to_be_visible()
    expect(ui_page.locator("#ref-R1")).to_have_count(0)
