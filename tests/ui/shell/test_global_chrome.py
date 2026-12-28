"""Global chrome: the components mounted OUTSIDE the routed view, held to the viewport by one
stylesheet block (styles/base.css) and by nothing else, and never one over another. Deleting that
block breaks no script, so only a look at the page finds it."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from machine_console import use_machine

# (label, selector, route, a selector proving the route rendered, viewport width)
# The rail and the LLM dock are on every page at every width, so both are asserted on the
# narrowest one the console supports — where the rail is the bottom bar and the dock parks above
# it. The screen docks mount only once there is such a screen (the machine dock: once a
# routine has one), and only where there is a rail to sit beside (base.css hides them below 861px),
# so they are asserted at a laptop width with one set.
CHROME = [
    ("llm-dock", "#llm-tasks", "#/routines", "table.list", 390),
    ("nav-rail", ".topbar", "#/routines", "table.list", 390),
    ("browser-dock", "#browser-dock", "#/routines", "table.list", 1400),
    ("machine-dock", "#machine-dock", "#/routines", "table.list", 1400),
]

#: True when the element, or an ancestor, is `position: fixed` — what "held to the viewport"
#: means for a dock that rides the #docks column rather than being fixed itself.
FIXED = """e => { for (let n = e; n; n = n.parentElement)
                    if (getComputedStyle(n).position === 'fixed') return true;
                  return false; }"""


@pytest.mark.parametrize(("label", "selector", "route", "ready", "width"), CHROME,
                         ids=[c[0] for c in CHROME])
def test_global_chrome_is_positioned_by_the_stylesheet(ui, ui_page, label, selector, route,
                                                       ready, width):
    """Each piece is `position: fixed`, itself or through the column that holds it: without its rule
    it lies in the document's flow, under the last card of the page."""
    if label == "browser-dock":
        ui.server_cfg.browser_view_url = "http://127.0.0.1:6080/vnc.html"
    if label == "machine-dock":
        use_machine(ui, "uir")
    ui_page.set_viewport_size({"width": width, "height": 900})
    ui_page.goto(f"{ui.url}/{route}")
    ui_page.wait_for_selector(ready)
    el = ui_page.locator(selector)
    expect(el).to_be_visible()
    assert el.evaluate(FIXED), (
        f"{label} lost its base.css block — it is in the document flow, not the viewport")


def test_the_llm_dock_wears_the_design_system(ui, ui_page):
    """A styled pill is round, set in the console's own face and sits on a plate, none of which a
    browser gives a button by itself."""
    ui_page.set_viewport_size({"width": 1400, "height": 900})
    ui_page.goto(f"{ui.url}/#/routines")
    pill = ui_page.locator(".lt-pill")
    expect(pill).to_be_visible()
    style = pill.evaluate("e => { const c = getComputedStyle(e);"
                          " return {r: c.borderRadius, f: c.fontFamily, bg: c.backgroundColor}; }")
    assert style["r"].startswith("20px"), f"pill is not round: {style['r']}"
    assert "Atkinson Hyperlegible Next" in style["f"], f"pill is a bare UA face: {style['f']}"
    assert style["bg"] not in ("rgba(0, 0, 0, 0)", "transparent"), "pill has no plate under it"


def test_the_llm_dock_clears_the_phone_bottom_bar(ui, ui_page):
    """On a phone the navigation rail is the bottom bar, so the corner the dock parks in is taken and
    it has to stand above the icons."""
    ui_page.set_viewport_size({"width": 390, "height": 844})
    ui_page.goto(f"{ui.url}/#/routines")
    expect(ui_page.locator(".lt-pill")).to_be_visible()
    gap = ui_page.evaluate(
        "() => document.querySelector('.topbar').getBoundingClientRect().top"
        " - document.querySelector('.lt-pill').getBoundingClientRect().bottom")
    assert gap > 0, f"the dock overlaps the bottom nav bar by {-gap:.0f}px"


def test_the_browser_dock_and_the_section_index_stand_apart(ui, ui_page):
    """An open preview is tall and the index of a long page is too: side by side on one edge, the
    dock would cover the index's last links."""
    ui.server_cfg.browser_view_url = "http://127.0.0.1:6080/vnc.html"
    ui_page.set_viewport_size({"width": 1960, "height": 950})
    ui_page.goto(f"{ui.url}/#/settings")
    ui_page.wait_for_selector("#sec-connections")
    dock, toc = ui_page.locator("#browser-dock"), ui_page.locator(".side-toc")
    expect(dock).to_be_visible()
    expect(toc).to_be_visible()
    expect(dock).not_to_have_class(re.compile(r"\bsd-collapsed\b"))

    overlap = ui_page.evaluate(
        "() => { const d = document.querySelector('#browser-dock').getBoundingClientRect(),"
        " t = document.querySelector('.side-toc').getBoundingClientRect();"
        " return Math.min(d.right, t.right) - Math.max(d.left, t.left); }")
    assert overlap <= 0, f"the dock and the section index overlap by {overlap:.0f}px"


def _open_every_dock(page) -> None:
    """Every dock at its fullest: a screen frame in both previews, as when their screens are live,
    and a stack of calls in the model-call panel."""
    for dock, note in (("#machine-dock", "state is unknown"), ("#browser-dock", "screen unreachable")):
        toggle = page.locator(f"{dock} .sd-toggle")
        if toggle.inner_text() == "show":
            toggle.click()
        # each settles first (no broker and no screen answers here), so the frame added below is
        # not swept away by the answer
        expect(page.locator(f"{dock} .sd-note")).to_contain_text(note)
    # a connected screen is a frame over one line: give each preview that, at its real size
    page.evaluate("""() => { for (const b of document.querySelectorAll('#docks .sd-body')) {
                               const f = document.createElement('iframe'), n = b.firstElementChild;
                               f.className = 'sd-frame'; n.textContent = 'read-only';
                               b.replaceChildren(f, n); } }""")
    if page.locator(".lt-pill").is_visible():      # the panel's open state is remembered
        page.locator(".lt-pill").click()
    page.evaluate("""() => {
      const fire = (d) => window.dispatchEvent(new CustomEvent("rsched-bus", { detail: d }));
      for (let i = 0; i < 14; i++) {
        fire({ event: "llm_task", status: "running", id: `t${i}`, phase: "started",
               endpoint: "e", model: "m", purpose: `call ${i}` });
      }
    }""")
    expect(page.locator(".lt-task")).to_have_count(14)


@pytest.mark.parametrize(("width", "height"), [(900, 700), (1280, 800), (1960, 1100)])
def test_open_docks_never_cover_each_other(ui, ui_page, width, height):
    """The docks are children of ONE fixed column, so opening one moves the others: at the narrowest
    width that shows the previews, on a laptop and on a wide screen."""
    ui.server_cfg.browser_view_url = "http://127.0.0.1:1/vnc.html"
    use_machine(ui, "uir")
    ui_page.set_viewport_size({"width": width, "height": height})
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("table.list")
    expect(ui_page.locator("#machine-dock")).to_be_visible()
    expect(ui_page.locator("#browser-dock")).to_be_visible()
    _open_every_dock(ui_page)

    boxes = ui_page.evaluate("""() => ['#machine-dock', '#browser-dock', '#llm-tasks'].map(s => {
        const r = document.querySelector(s).getBoundingClientRect();
        return { s, top: r.top, bottom: r.bottom, left: r.left, right: r.right }; })""")
    for i, a in enumerate(boxes):
        assert a["bottom"] - a["top"] > 20, f"{a['s']} is not open: {a}"
        assert a["top"] >= 0 and a["bottom"] <= height, f"{a['s']} leaves the viewport: {a}"
        for b in boxes[i + 1:]:
            across = min(a["right"], b["right"]) - max(a["left"], b["left"])
            down = min(a["bottom"], b["bottom"]) - max(a["top"], b["top"])
            assert across <= 0 or down <= 0, (
                f"{a['s']} and {b['s']} overlap by {across:.0f}x{down:.0f}px at {width}px: "
                f"{a} / {b}")
