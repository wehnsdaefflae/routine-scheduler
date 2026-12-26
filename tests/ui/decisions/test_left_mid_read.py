"""A console view acts only while it is mounted: one that was left while its first read was still
out draws nothing over the page that replaced it, and is released once that read lands."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from ui_helpers import (
    bus_event,
    held_requests,
    round_trip,
    start_conversation,
    until,
    watch_requests,
)

#: view -> (its hash, the first read it is left on, what it goes on asking for while mounted)
VIEWS = {
    "decisions": ("#/questions", r"/api/questions\?settled=\d+$", r"/api/questions\?settled="),
    "messages": ("#/messages", r"/api/items\?.*type=summary", r"/api/hook-activity"),
    "conversation": ("#/conversations/{slug}", r"/api/conversations/{slug}$",
                     r"/api/conversations$"),
}

#: Count every change of the nodes the view has drawn so far, wherever they are by then.
WATCH_DRAWN = """() => {
  const drawn = [...document.querySelector('#view').children];
  window.__redrawn = 0;
  const seen = new MutationObserver((changes) => { window.__redrawn += changes.length; });
  for (const node of drawn) seen.observe(node, { childList: true, subtree: true });
  return drawn.length;
}"""


@pytest.mark.parametrize("name", VIEWS)
def test_a_view_left_during_its_first_read_neither_draws_nor_listens(ui, ui_page, name):
    """The teardown a view returns cannot run before its render has: the late answer must reach a
    page that is gone, and the bus listeners the render arms after it must go with it."""
    slug, _home = start_conversation(ui, ui_page, "Plan the trip.")
    address, first_read, while_mounted = (part.replace("{slug}", slug) for part in VIEWS[name])
    ui.seed_question("uir", "q-late", "Which colour?")
    ui_page.goto(f"{ui.url}/#/help")
    ui_page.wait_for_selector("#view h1")
    acts = re.compile(while_mounted)
    out: list = []
    ui_page.on("request", lambda r: out.append(r) if acts.search(r.url) else None)
    for over in ("requestfinished", "requestfailed"):
        ui_page.on(over, lambda r: out.remove(r) if r in out else None)

    with held_requests(ui_page, re.compile(first_read)) as held:
        ui_page.evaluate("(address) => { location.hash = address; }", address)
        until(lambda: held, what="the view's first read", page=ui_page)
        assert ui_page.evaluate(WATCH_DRAWN), "the view has drawn nothing to watch"
        ui_page.evaluate("() => { location.hash = '#/help'; }")
        expect(ui_page.locator("#view h1")).to_have_text("Help")
    # a listener whose own read is still out would let the event below pass
    until(lambda: not out, what="the end of the reads the view began", page=ui_page)
    round_trip(ui_page)

    expect(ui_page.locator("#view h1")).to_have_text("Help")
    expect(ui_page.locator("#view").locator(".question-item, .filterbar, .conv-head")
           ).to_have_count(0)
    asked = watch_requests(ui_page, acts)
    # a list that changed is painted by every reader still subscribed, the gone page's included
    ui.seed_question("uir", "q-later", "Which size?")
    ui_page.evaluate("() => { window.__redrawn = 0; }")
    bus_event(ui_page, "run_finished", run_id="uir:20260714-070000", state="finished")
    ui_page.evaluate("() => import('/static/data/questions-store.js')"
                     ".then(async (store) => { await store.loadQuestions(); })")
    round_trip(ui_page)
    assert ui_page.evaluate("window.__redrawn") == 0, f"the {name} view still paints"
    assert asked == [], f"the {name} view still acts after it was left: {asked}"
