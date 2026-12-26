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

RUN_TS = "20260714-070000"

#: view -> (its hash, the first read it is left on, what it goes on asking for while mounted)
VIEWS = {
    "decisions": ("#/questions", r"/api/questions\?settled=\d+$", r"/api/questions\?settled="),
    "messages": ("#/messages", r"/api/items\?.*type=summary", r"/api/hook-activity"),
    "conversation": ("#/conversations/{slug}", r"/api/conversations/{slug}$",
                     r"/api/conversations$"),
    "routine": ("#/routine/uir", r"/api/routines/uir$", r"/api/routines/uir(/|$)"),
    "routines": ("#/routines", r"/api/routines$", r"/api/routines$"),
    "run": (f"#/run/uir:{RUN_TS}", rf"/api/runs/uir:{RUN_TS}$", rf"/api/runs/uir:{RUN_TS}"),
}
#: Every read but the event stream, which stays open.
ENDING_READ = re.compile(r"/api/(?!events)")
#: Past the longest wait between two reads a mounted view makes, and any bus settle time.
LATER_MS = 6000

#: Note every change of the nodes the view has drawn so far, wherever they are by then.
WATCH_DRAWN = """() => {
  const drawn = [...document.querySelector('#view').children];
  window.__redrawn = [];
  const seen = new MutationObserver((changes) => { window.__redrawn.push(
    ...changes.map((c) => c.target.outerHTML?.slice(0, 120) || c.target.textContent)); });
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
    ui.seed_run("uir", RUN_TS, "running")
    ui_page.clock.install()
    ui_page.goto(f"{ui.url}/#/help")
    ui_page.wait_for_selector("#view h1")
    acts = re.compile(while_mounted)
    out: list = []
    ui_page.on("request", lambda r: out.append(r) if ENDING_READ.search(r.url) else None)
    for over in ("requestfinished", "requestfailed"):
        ui_page.on(over, lambda r: out.remove(r) if r in out else None)

    with held_requests(ui_page, re.compile(first_read)) as held:
        ui_page.evaluate("(address) => { location.hash = address; }", address)
        until(lambda: held, what="the view's first read", page=ui_page)
        assert ui_page.evaluate(WATCH_DRAWN), "the view has drawn nothing to watch"
        ui_page.evaluate("() => { location.hash = '#/help'; }")
        expect(ui_page.locator("#view h1")).to_have_text("Help")
    # one still out paints what the view drew, and hides a listener that waits for it
    for _answer_and_what_it_asks_for in range(3):
        until(lambda: not out, what="the end of the reads the view began", page=ui_page)
        round_trip(ui_page)

    expect(ui_page.locator("#view h1")).to_have_text("Help")
    expect(ui_page.locator("#view").locator(".question-item, .filterbar, .conv-head")
           ).to_have_count(0)
    asked = watch_requests(ui_page, acts)
    # a list that changed is painted by every reader still subscribed, the gone page's included
    ui.seed_question("uir", "q-later", "Which size?")
    ui_page.evaluate("() => { window.__redrawn = []; }")
    bus_event(ui_page, "run_finished", run_id=f"uir:{RUN_TS}", state="finished")
    ui_page.evaluate("() => import('/static/data/questions-store.js')"
                     ".then(async (store) => { await store.loadQuestions(); })")
    ui_page.clock.run_for(LATER_MS)
    round_trip(ui_page)
    redrawn = ui_page.evaluate("window.__redrawn")
    assert redrawn == [], f"the {name} view still paints: {redrawn}"
    assert asked == [], f"the {name} view still acts after it was left: {asked}"


def test_a_conversation_left_during_its_detail_read_is_never_built(ui, ui_page):
    """Built after the reader has gone, it would begin every read of its rail and a live tail, and
    paint their answers into a page nobody can see."""
    slug, _home = start_conversation(ui, ui_page, "Plan the trip.")
    ui_page.goto(f"{ui.url}/#/help")
    ui_page.wait_for_selector("#view h1")
    with held_requests(ui_page, re.compile(f"/api/conversations/{slug}$")) as held:
        ui_page.evaluate("(slug) => { location.hash = `#/conversations/${slug}`; }", slug)
        until(lambda: held, what="the conversation's detail read", page=ui_page)
        begun = watch_requests(ui_page, re.compile(rf"/api/(conversations/{slug}/|runs/{slug}:)"))
        ui_page.evaluate("() => { location.hash = '#/help'; }")
        expect(ui_page.locator("#view h1")).to_have_text("Help")
    round_trip(ui_page)
    assert begun == []


def test_a_run_that_ends_while_a_conversation_page_mounts_is_in_its_list(ui, ui_page):
    """The list was read before the thread, so an event in between concerns a list that is already
    old, and nothing else would read it again before the next interval."""
    slug, _home = start_conversation(ui, ui_page, "Plan the trip.")
    ui_page.goto(f"{ui.url}/#/help")
    ui_page.wait_for_selector("#view h1")
    with held_requests(ui_page, re.compile(f"/api/conversations/{slug}$")) as held:
        ui_page.evaluate("(slug) => { location.hash = `#/conversations/${slug}`; }", slug)
        until(lambda: held, what="the conversation's detail read", page=ui_page)
        with ui_page.expect_request(re.compile("/api/conversations$"), timeout=5_000):
            bus_event(ui_page, "run_finished", run_id=f"{slug}:{RUN_TS}", state="finished")
