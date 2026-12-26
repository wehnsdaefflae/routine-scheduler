"""The Decisions page says which questions hold work up: a BLOCKING one stopped its run from doing
its job, a CLOSING one only shapes the next run, whatever became of the run that asked."""

from __future__ import annotations

from playwright.sync_api import expect

HEADS = ".q-group-head"


def test_a_blocking_class_ask_bands_as_blocking_though_its_run_ended(ui, ui_page):
    """Nothing is parked any more and the work is still blocked, so the record's class decides and
    not the run's state."""
    ui.seed_question("uir", "q-20260714-070000-1", "May I drop the old column?",
                     asked="20260714-070000", extra={"class": "blocking"})

    ui_page.goto(f"{ui.url}/#/questions")
    heads = ui_page.locator(HEADS)
    expect(heads).to_have_count(1)
    expect(heads.nth(0)).to_contain_text("Blocking")
    expect(heads.nth(0)).to_contain_text("could not do its job")
    card = ui_page.locator(".question-item", has_text="old column")
    expect(card).to_have_count(1)


def test_a_closing_class_ask_bands_as_closing_though_its_run_is_alive(ui, ui_page):
    """The other direction: the run goes on, so this question is with what merely waits."""
    ui.seed_run("uir", "20260714-080000", "running")
    ui.seed_question("uir", "q-20260714-080000-2", "Keep polling hourly?",
                     asked="20260714-080000", extra={"class": "closing"})

    ui_page.goto(f"{ui.url}/#/questions")
    heads = ui_page.locator(HEADS)
    expect(heads).to_have_count(1)
    expect(heads.nth(0)).to_contain_text("Closing")
    expect(heads.nth(0)).to_contain_text("shapes the next")
    card = ui_page.locator(".question-item", has_text="polling hourly")
    expect(card).to_have_count(1)


def test_both_classes_at_once_render_blocking_first(ui, ui_page):
    """One band each, and the one that holds work up on top."""
    ui.seed_question("uir", "q-20260714-070000-3", "May I drop the old column?",
                     asked="20260714-070000", extra={"class": "blocking"})
    ui.seed_run("uir", "20260714-080000", "running")
    ui.seed_question("uir", "q-20260714-080000-4", "Keep polling hourly?",
                     asked="20260714-080000", extra={"class": "closing"})

    ui_page.goto(f"{ui.url}/#/questions")
    heads = ui_page.locator(HEADS)
    expect(heads).to_have_count(2)
    expect(heads.nth(0)).to_contain_text("Blocking")
    expect(heads.nth(1)).to_contain_text("Closing")


def test_an_access_request_without_a_class_key_reads_as_blocking(ui, ui_page):
    """A record without a class is read by its subject: a run asks for access because something it
    meant to do needs it."""
    ui.seed_question("uir", "q-20260714-070000-5", "May I write to the share?",
                     asked="20260714-070000", request=["fs-write:/srv/share"])

    ui_page.goto(f"{ui.url}/#/questions")
    heads = ui_page.locator(HEADS)
    expect(heads).to_have_count(1)
    expect(heads.nth(0)).to_contain_text("Blocking")


def test_the_filter_chips_count_the_same_two_buckets(ui, ui_page):
    """The chips read the same split as the bands, so none offers a filter the page then shows under
    another name."""
    ui.seed_question("uir", "q-20260714-070000-6", "May I drop the old column?",
                     asked="20260714-070000", extra={"class": "blocking"})
    ui.seed_run("uir", "20260714-080000", "running")
    ui.seed_question("uir", "q-20260714-080000-7", "Keep polling hourly?",
                     asked="20260714-080000", extra={"class": "closing"})

    ui_page.goto(f"{ui.url}/#/questions")
    ui_page.get_by_label("Filter and sort decisions").click()   # the chips ride the menu
    blocking = ui_page.locator(".more-pop button", has_text="Blocking")
    closing = ui_page.locator(".more-pop button", has_text="Closing")
    expect(blocking).to_have_count(1)
    expect(closing).to_have_count(1)
    expect(blocking).to_contain_text("1")
    expect(closing).to_contain_text("1")
    # and the chip really filters: picking Closing leaves the one closing band
    closing.click()
    heads = ui_page.locator(HEADS)
    expect(heads).to_have_count(1)
    expect(heads.nth(0)).to_contain_text("Closing")
