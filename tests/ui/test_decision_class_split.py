"""The Decisions page splits by CLASS, not by whose process is parked — D212 increment (c)."""

from __future__ import annotations

from playwright.sync_api import expect

HEADS = ".q-group-head"


def test_a_blocking_class_ask_bands_as_blocking_though_its_run_ended(ui, ui_page):
    """The point of the increment. `blocks_work: true` is the run saying it could not do its
    job without this; the run then ended. Nothing is parked, and the work is still blocked.
    """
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
    """The other direction: the run is still going, and this question did not stop it. It
    belongs with what merely waits, never with what is holding work up.
    """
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
    """One band each, and the one holding work up on top — the glance the split exists for."""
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
    """`askclass.of`'s subject default, which every record filed before increment (a) relies
    on: the run asked for the entity because something it meant to do needs it.
    """
    ui.seed_question("uir", "q-20260714-070000-5", "May I write to the share?",
                     asked="20260714-070000", request=["fs-write:/srv/share"])

    ui_page.goto(f"{ui.url}/#/questions")
    heads = ui_page.locator(HEADS)
    expect(heads).to_have_count(1)
    expect(heads.nth(0)).to_contain_text("Blocking")


def test_the_filter_chips_count_the_same_two_buckets(ui, ui_page):
    """The toolbar reads from the same derivation as the bands, so a chip can never offer a
    filter the page then renders under another name.
    """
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
