"""One card for each item of the maintenance record, whichever stream holds it: its status, where it
came from, what addressed it, what it settled, and how long it has stood."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from helpers import seed_reports
from messages_page import open_messages, seed_record


def test_every_type_of_item_has_a_card_with_its_status_and_history(ui, ui_page, make_routine):
    """A finding, a decision, a filed report and an item that survives only in the changelog. The
    last says so instead of inventing prose, and a changelog row matched by its words is marked as
    a guess beside one that is linked."""
    seed_record(ui, make_routine)
    open_messages(ui, ui_page)
    expect(ui_page.locator(".sub")).to_contain_text("findings, decisions and reports")
    expect(ui_page.locator("#ref-F1")).to_contain_text("The thing is broken")
    expect(ui_page.locator("#ref-F1")).to_contain_text("unknown")   # no status on disk yet
    expect(ui_page.locator("#ref-D1")).to_contain_text("Pick a path")
    expect(ui_page.locator("#ref-D1")).to_contain_text("open")
    expect(ui_page.locator("#ref-R1")).to_contain_text("A util blew up")
    expect(ui_page.locator("#ref-R1")).to_contain_text("report")
    expect(ui_page.locator("#ref-R1")).to_contain_text("addressed")  # explicit items: link

    # the archive-only item (F7 lives only in the changelog) carries no prose of its own
    expect(ui_page.locator("#ref-F7")).to_contain_text("archive")
    expect(ui_page.locator("#ref-F7")).to_contain_text("addressed")

    # an item's own history: R1's explicit link vs F7's prose match, labelled
    ui_page.locator("#ref-R1 details summary").click()
    expect(ui_page.locator("#ref-R1")).to_contain_text("linked")
    ui_page.locator("#ref-F7 details summary").click()
    expect(ui_page.locator("#ref-F7")).to_contain_text("best-effort")


def test_a_settling_reply_names_the_rows_it_finished_on_its_card(ui, ui_page, make_routine):
    """A reply may finish several rows: its card names each with its subject, and each of them
    reads settled and names the reply."""
    make_routine(slug="self-audit")
    rows = [
        {"id": "R1", "ts": "2026-09-10T08:00:00+00:00", "routine": "self-audit",
         "run_id": "self-audit:1", "target": "steward-hub-maintainer", "title": "first thing"},
        {"id": "R2", "ts": "2026-09-10T08:01:00+00:00", "routine": "self-audit",
         "run_id": "self-audit:1", "target": "steward-hub-maintainer", "title": "second thing"},
        {"id": "R3", "ts": "2026-09-11T08:00:00+00:00", "routine": "steward-hub-maintainer",
         "run_id": "shm:1", "target": "self-audit", "title": "both of those are done",
         "answers": "R1", "settles": ["R2"], "closes": True},
    ]
    seed_reports(ui.routines, rows)

    open_messages(ui, ui_page)
    # an id takes on its subject once the one read of the titles lands
    expect(ui_page.locator("#ref-R3")).to_contain_text("answers R1 — first thing — closes it")
    expect(ui_page.locator("#ref-R3")).to_contain_text("settles R2 — second thing")
    expect(ui_page.locator("#ref-R1")).to_contain_text("settled")
    expect(ui_page.locator("#ref-R2")).to_contain_text("settled")
    expect(ui_page.locator("#ref-R2")).to_contain_text("answered by R3 — both of those are done")


def test_the_link_to_the_report_that_took_a_row_over_lands_on_its_card(ui, ui_page, make_routine):
    """The link names a card, so it opens the list that holds it: the page's default list is the
    unread summaries, where no report stands."""
    make_routine(slug="self-audit")
    seed_reports(ui.routines, [
        {"id": "R1", "ts": "2026-09-10T08:00:00+00:00", "routine": "uir", "run_id": "uir:1",
         "target": "self-audit", "title": "the first sighting"},
        {"id": "R2", "ts": "2026-09-11T08:00:00+00:00", "routine": "uir", "run_id": "uir:2",
         "target": "self-audit", "title": "the whole problem", "supersedes": ["R1"]},
        {"id": "R1", "event": "superseded", "ts": "2026-09-11T08:00:00+00:00", "by": "R2",
         "to": "self-audit"}])
    ui_page.goto(f"{ui.url}/#/messages?focus=R1")
    link = ui_page.locator("#ref-R1").get_by_title("the report that took this over")
    expect(link).to_have_text("R2")
    link.click()
    expect(ui_page).to_have_url(re.compile(r"focus=R2"))
    expect(ui_page.locator("#ref-R2")).to_contain_text("the whole problem")


def test_an_age_that_is_only_a_lower_bound_says_so(ui, ui_page, make_routine):
    """The changelog proves that F1 existed on a day, not that it began then, so its age and its
    date are both hedged: shown bare, the day would read as its birthday."""
    changelog = ('{"ts": "2026-07-15T09:00:00+00:00", "commit": "aaaa1111", '
                 '"run_id": "self-audit:1", "items": ["F1"], '
                 '"summary": "0.90.0 \\u2014 F1 was addressed once"}\n')
    seed_record(ui, make_routine, changelog=changelog)
    open_messages(ui, ui_page)
    age = ui_page.locator("#ref-F1 [data-first-seen]")
    expect(age).to_be_visible()
    expect(age).to_contain_text("age")
    expect(age).to_contain_text("or more")
    expect(age).to_contain_text("or earlier")
    expect(age).to_have_attribute("data-first-seen-floor", "1")
    expect(age).to_contain_text("2026-07-15")
    assert "true first sight is unknown" in (age.get_attribute("title") or "")


def test_a_reports_age_is_exact(ui, ui_page, make_routine):
    """Its filing is in the ledger and is never rewritten, so nothing is hedged."""
    seed_record(ui, make_routine)
    open_messages(ui, ui_page)
    age = ui_page.locator("#ref-R1 [data-first-seen]")
    expect(age).to_be_visible()
    expect(age).to_have_attribute("data-first-seen-floor", "0")
    expect(age).to_contain_text("2026-07-14")
    assert "or earlier" not in (age.text_content() or "")
    assert "or more" not in (age.text_content() or "")
