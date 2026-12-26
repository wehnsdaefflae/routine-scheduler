"""No page is wider than a phone's screen: the navigation bar is fixed to a viewport that an
overflowing document stretches, so a page that pans sideways takes the navigation with it."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from viewports import LONG_TOKEN, NAV, PHONE

#: Every destination of the rail; their number is the number of the bar's icons.
NAV_ROUTES = ("#/", "#/routines", "#/messages", "#/changes", "#/stats", "#/questions",
              "#/library", "#/settings", "#/help")

#: The pages of ONE thing, which no icon leads to.
DETAIL_ROUTES = ("#/routine/uir", "#/library/rule/ask-policy", "#/changes/uir",
                 "#/run/uir:20260904-000353")


def _seed_wide_transcript(ui, slug: str, ts: str) -> None:
    """A run whose transcript holds an unbreakable word in every place that shows text: the narration,
    an observation, a message, an error and the finish banner."""
    run_dir = ui.seed_run(slug, ts, "finished", summary=f"done — wrote {LONG_TOKEN}")
    events = [
        {"type": "assistant_action", "turn": 1, "ts": "2026-09-04T00:03:53+00:00",
         "payload": {"kind": "util", "name": "codemap", "note": f"seen: {LONG_TOKEN}",
                     "say": f"Reading {LONG_TOKEN} to see what the last pass recorded."}},
        {"type": "observation", "turn": 1,
         "payload": {"kind": "util", "output": f"wrote {LONG_TOKEN}"}},
        {"type": "user_injection", "turn": 1, "payload": {"text": f"check {LONG_TOKEN} too"}},
        {"type": "error", "turn": 1, "payload": {"error": f"failed at {LONG_TOKEN}"}},
        {"type": "finish", "turn": 2, "turns": 2, "usage_total": {"in": 10, "out": 4},
         "payload": {"status": "ok", "summary": f"Report at {LONG_TOKEN}."}},
    ]
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        for ev in events:
            fh.write(json.dumps(ev) + "\n")


def _fits(ui_page, selector: str, width: int) -> int:
    """How many matching elements are displayed AND sit inside `width` CSS pixels of the
    LEFT edge of the document. `width` is the emulated device width the test set — never
    `window.innerWidth`, which the overflowing document itself inflates.
    """
    return ui_page.evaluate(
        """([sel, width]) => [...document.querySelectorAll(sel)].filter((n) => {
            const r = n.getBoundingClientRect(); const s = getComputedStyle(n);
            return s.display !== "none" && s.visibility !== "hidden"
                && r.width > 0 && r.height > 0
                && r.left >= -1 && r.right <= width + 1;
        }).length""", [selector, width])


def test_the_bottom_bar_shows_every_destination_over_a_wide_transcript(ui, ui_page):
    """Each destination is displayed and inside the device's width, beside the page most likely to
    be too wide."""
    _seed_wide_transcript(ui, "uir", "20260904-000353")
    ui_page.set_viewport_size(PHONE)
    ui_page.goto(f"{ui.url}/#/run/uir:20260904-000353")
    expect(ui_page.locator(NAV).first).to_be_visible()
    expect(ui_page.locator(NAV)).to_have_count(len(NAV_ROUTES))
    assert _fits(ui_page, NAV, PHONE["width"]) == len(NAV_ROUTES)


def test_no_page_scrolls_sideways_on_a_phone(ui, ui_page):
    """A child may scroll sideways, as a table or a code block does; the DOCUMENT may not. The pages
    of one thing are where the wide widgets live: a model picker, an editor, a transcript."""
    _seed_wide_transcript(ui, "uir", "20260904-000353")
    ui_page.set_viewport_size(PHONE)
    too_wide = {}
    for route in (*NAV_ROUTES, *DETAIL_ROUTES):
        ui_page.goto(f"{ui.url}/{route}")
        expect(ui_page.locator(NAV).first).to_be_visible()
        ui_page.wait_for_load_state("networkidle")      # its own reads have painted
        width = ui_page.evaluate("() => document.documentElement.scrollWidth")
        if width > PHONE["width"] + 1:
            too_wide[route] = width
    assert not too_wide, f"the document scrolls sideways at {PHONE['width']}px: {too_wide}"
