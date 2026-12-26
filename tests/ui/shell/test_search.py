"""The search box in the head of every page: full text over the whole instance, its hits grouped by
routine and one step away, by mouse or by keyboard."""

from __future__ import annotations

from playwright.sync_api import expect

from rsched.core.paths import append_jsonl
from ui_helpers import held_requests, round_trip, until


def _say_event(run_dir, say, *, turn=1, phase=""):
    append_jsonl(run_dir / "transcript.jsonl", {
        "ts": "2026-07-15T12:00:01+00:00", "type": "assistant_action", "turn": turn,
        "phase": phase, "payload": {"say": say, "kind": "util", "name": "x"}})


def test_a_hit_shows_its_match_and_opens_the_run(ui, ui_page):
    """The match is marked in the words around it, under the routine it is from, and the list goes
    once the hit was followed."""
    run = ui.seed_run("uir", "20260714-100000", "finished", summary="all done")
    _say_event(run, "zebra migration telemetry captured", phase="gather")
    ui_page.goto(f"{ui.url}/#/routines")
    box = ui_page.locator("#global-search input")
    box.click()
    box.fill("zebra")
    hit = ui_page.locator(".gs-pop .gs-hit").first
    expect(hit).to_be_visible()
    expect(hit).to_contain_text("zebra")
    expect(hit.locator("mark")).to_contain_text("zebra")
    expect(ui_page.locator(".gs-pop .gs-group")).to_contain_text("uir")
    hit.click()
    ui_page.wait_for_url(f"{ui.url}/#/run/uir:20260714-100000")
    expect(ui_page.locator(".gs-pop")).to_be_hidden()


def test_a_search_without_a_hit_says_so(ui, ui_page):
    """`/` reaches the box from anywhere and Escape leaves it."""
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1:has-text('Routines')")
    ui_page.keyboard.press("/")
    box = ui_page.locator("#global-search input")
    expect(box).to_be_focused()
    box.fill("xyzzy-nothing-matches-this")
    expect(ui_page.locator(".gs-pop .gs-empty")).to_contain_text("no matches")
    ui_page.keyboard.press("Escape")
    expect(ui_page.locator(".gs-pop")).to_be_hidden()


def test_the_shortcut_is_visible_in_the_box_it_opens(ui, ui_page):
    """The key stands in the box, steps aside for what is typed, and is absent on a phone, where
    there is no keyboard to press it on."""
    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/routines")
    key = ui_page.locator(".gsearch .gs-key")
    expect(key).to_be_visible()
    expect(key).to_have_text("/")
    ui_page.locator("#global-search input").click()
    expect(key).to_be_hidden()

    ui_page.set_viewport_size({"width": 390, "height": 844})
    ui_page.reload()
    ui_page.wait_for_selector("#global-search input")
    expect(ui_page.locator(".gsearch .gs-key")).to_be_hidden()


def test_a_click_elsewhere_drops_the_search_still_in_flight(ui, ui_page):
    """An answer that lands after the reader turned away must not open the dropdown over the page."""
    ui_page.goto(f"{ui.url}/#/routines")
    box = ui_page.locator("#global-search input")
    with held_requests(ui_page, "**/api/search?*") as held:
        box.fill("zebra")
        until(lambda: held, what="the search to be asked for", page=ui_page)
        ui_page.locator("h1").click()
    round_trip(ui_page)
    expect(box).to_have_attribute("aria-expanded", "false")

    box.focus()                                      # what the box still says is asked again
    expect(ui_page.locator(".gs-pop .gs-empty")).to_contain_text("no matches")


def test_the_keyboard_walks_the_hits_from_either_end_and_enter_follows(ui, ui_page):
    """Up from no hit is the last one, and down from the last is the first."""
    hits = [{"kind": "ledger", "home": "routine", "slug": slug, "snippet": "zebra"}
            for slug in ("uir", "second", "third")]
    ui_page.route("**/api/search?*", lambda route: route.fulfill(json={"hits": hits}))
    ui_page.goto(f"{ui.url}/#/stats")
    box = ui_page.locator("#global-search input")
    box.fill("zebra")
    expect(ui_page.locator(".gs-hit")).to_have_count(3)
    box.press("ArrowUp")
    expect(box).to_have_attribute("aria-activedescendant", "gs-opt-2")
    box.press("ArrowDown")
    expect(ui_page.locator(".gs-hit.active")).to_have_attribute("href", "#/routine/uir")
    box.press("Enter")
    ui_page.wait_for_url(f"{ui.url}/#/routine/uir")
    expect(ui_page.locator(".gs-pop")).to_be_hidden()
