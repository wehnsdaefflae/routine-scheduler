"""The layouts of the console that can break only on a phone."""

from __future__ import annotations

from playwright.sync_api import expect

from rsched.fleet import lanes
from ui_helpers import start_conversation
from viewports import LONG_TOKEN, PHONE

DESKTOP = {"width": 1400, "height": 900}


def _doc_width(page) -> int:
    return page.evaluate("() => document.documentElement.scrollWidth")


def _start_conversation(ui, ui_page) -> str:
    """One conversation, made the way a person makes one (the composer posts and routes)."""
    ui_page.set_viewport_size(DESKTOP)
    return start_conversation(ui, ui_page, "Look at the console on a phone.")[0]


def test_the_answer_placeholder_is_not_clipped_on_a_phone(ui, ui_page):
    """The answer field of a waiting run starts one row high, and at this width its placeholder, which
    names the key that sends, takes two: the field grows to hold it."""
    ui.seed_run("uir", "20260715-090000", "waiting_user",
                question={"qid": "q-ph", "question": "Which way?", "options": [],
                          "default": "", "asked": "20260715-090000"})
    ui_page.set_viewport_size(PHONE)
    ui_page.goto(f"{ui.url}/#/run/uir:20260715-090000")
    box = ui_page.locator("textarea.answer-input").first
    expect(box).to_be_visible()
    clipped = ui_page.evaluate(
        """() => { const t = document.querySelector("textarea.answer-input");
                   return {box: t.clientHeight, text: t.scrollHeight}; }""")
    assert clipped["text"] <= clipped["box"] + 1, (
        f"the answer placeholder is clipped at {PHONE['width']}px: the field is "
        f"{clipped['box']}px tall and its text needs {clipped['text']}px")
    assert "Ctrl+Enter" in (box.get_attribute("placeholder") or "")


def test_a_dropdown_cannot_widen_a_conversation_on_a_phone(ui, ui_page):
    """A `<select>` is as wide as its widest OPTION, so one long model name in the conversation's head
    can stretch the whole document and take the fixed bottom bar with it."""
    slug = _start_conversation(ui, ui_page)
    ui_page.set_viewport_size(PHONE)
    ui_page.goto(f"{ui.url}/#/conversations/{slug}")
    sel = ui_page.locator(".conv-model select").first
    expect(sel).to_be_visible()
    ui_page.evaluate(
        """(name) => document.querySelectorAll(".conv-model select").forEach((s) => {
            const o = document.createElement("option");
            o.value = name; o.textContent = name; o.selected = true; s.append(o);
        })""", f"Fable Max Reasoning {LONG_TOKEN}")
    assert _doc_width(ui_page) <= PHONE["width"] + 1, (
        f"a model name widened the conversation to {_doc_width(ui_page)}px")


def test_the_bottom_bar_gives_every_destination_its_own_glyph(ui, ui_page):
    """A narrow rail drops its labels, so the glyph IS the destination and no two may look alike."""
    ui_page.set_viewport_size(PHONE)
    ui_page.goto(f"{ui.url}/#/routines")
    expect(ui_page.locator(".topbar nav a[data-nav]").first).to_be_visible()
    shapes = ui_page.evaluate(
        """() => Object.fromEntries([...document.querySelectorAll(".topbar nav a[data-nav]")]
            .map((a) => [a.dataset.nav,
                         [...a.querySelectorAll("svg *")].map((n) => n.getAttribute("d")
                           || n.tagName + (n.getAttribute("r") || "")).join("|")]))""")
    assert len(set(shapes.values())) == len(shapes), f"two destinations share a glyph: {shapes}"


def test_a_stacked_table_keeps_every_cell_on_a_phone_screen(ui, ui_page):
    """A table that scrolls sideways says so nowhere, so on a phone its last columns are ones nobody
    knows of. A stacked one lays each row out as lines instead."""
    ui_page.set_viewport_size(PHONE)
    for route, ready in (("#/routines", "table.list.stack"), ("#/library", "table.list.stack")):
        ui_page.goto(f"{ui.url}/{route}")
        ui_page.wait_for_selector(ready)
        ui_page.wait_for_load_state("networkidle")
        spilled = ui_page.evaluate(
            """(width) => [...document.querySelectorAll("table.list.stack td")]
                .filter((td) => td.textContent.trim()
                    && td.getBoundingClientRect().right > width + 1)
                .map((td) => td.textContent.trim().slice(0, 48))""", PHONE["width"])
        assert not spilled, f"{route}: cells past the screen edge: {spilled}"


def test_a_lane_row_offers_its_controls_on_a_phone(ui, ui_page):
    """A lane's run, pause and edit stand at the far end of its row, beyond a phone's edge unless the
    row wraps."""
    lanes.create(ui.routines, name="Every weekday morning before the standup",
                 members=[{"slug": "uir"}], cron="0 7 * * 1-5")
    ui_page.set_viewport_size(PHONE)
    ui_page.goto(f"{ui.url}/#/routines")
    run = ui_page.locator("[data-lane-run]").first
    expect(run).to_be_visible()
    box = run.bounding_box()
    assert box and box["x"] + box["width"] <= PHONE["width"] + 1, (
        f"the lane's run control sits off-screen at {box}")


def test_the_page_name_is_not_repeated_over_every_phone_page(ui, ui_page):
    """A breadcrumb of one part is the page's own name, which its heading and the lit icon already say;
    a deeper one says where you are and keeps ONE row beside the search box."""
    ui.seed_run("uir", "20260904-000353", "finished", summary="done")
    ui_page.set_viewport_size(PHONE)
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector(".page-head h1")
    expect(ui_page.locator("#crumbs .here")).to_be_hidden()

    ui_page.goto(f"{ui.url}/#/run/uir:20260904-000353")
    ui_page.wait_for_selector(".run-main")
    here = ui_page.locator("#crumbs .here")
    expect(here).to_be_visible()
    bar = ui_page.locator(".workbar").bounding_box()
    assert bar and bar["height"] <= 70, f"the workbar wraps to {bar['height']:.0f}px on a phone"


def test_the_idle_llm_dock_is_a_glyph_at_every_width(ui, ui_page):
    """The dock lies over the corner of every page, so with nothing to report it is no wider than its
    glyph; with work in flight it wears the count."""
    for size in (DESKTOP, PHONE):
        ui_page.set_viewport_size(size)
        ui_page.goto(f"{ui.url}/#/routines")
        pill = ui_page.locator(".lt-pill")
        expect(pill).to_be_visible()
        width = pill.bounding_box()["width"]
        assert width <= 48, f"the idle dock is a {width:.0f}px pill at {size['width']}px"
    ui_page.evaluate("""() => window.dispatchEvent(new CustomEvent("rsched-bus", { detail: {
      event: "llm_task", status: "running", id: "t1", phase: "started", endpoint: "e",
      model: "m", purpose: "probe" } }))""")
    expect(ui_page.locator(".lt-pill.active .lt-pill-n")).to_have_text("1")


def test_the_run_rail_does_not_come_before_the_run_on_a_phone(ui, ui_page):
    """A phone has no column for the rail, which then stands in the page's flow: open, it would put
    its file list between the reader and the run's summary."""
    ui.seed_run("uir", "20260904-000353", "finished", summary="it worked")
    ui_page.set_viewport_size(PHONE)
    ui_page.goto(f"{ui.url}/#/run/uir:20260904-000353")
    # the page's other rail, on the left, lists the runs (tests/ui/run/test_routine_rail.py)
    rail = ui_page.locator(".run-view > .run-rail:not(.left)")
    expect(rail).to_be_visible()
    assert rail.evaluate("e => e.open") is False, "the run rail opens over the run on a phone"
