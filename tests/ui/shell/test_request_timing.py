"""The console times itself: a slow request, a page load and a navigation each leave one trace row
with the wait in it, and a wait that spans a hidden tab says that it is not the server's
(data/trace.js)."""

from __future__ import annotations

import datetime as dt
import json
import re

import pytest

from ui_helpers import elapse, held_requests, until

HELD_MS = 1800           # over trace.js's floor for a request worth a row
FLUSH_MS = 6000          # over its batching window

#: What `document.visibilityState` says, for a tab the test can hide and show.
VISIBILITY = """window.__vis = %r;
Object.defineProperty(document, 'visibilityState',
                      { configurable: true, get: () => window.__vis });"""


def _rows(ui, kind: str) -> list[dict]:
    return [r for p in sorted((ui.routines / ".ui-traces").glob("*.jsonl"))
            for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()
            for r in [json.loads(ln)] if r.get("kind") == kind]


def _row(ui, page, kind: str, target: str = "") -> dict:
    """The first stored row of `kind`, about `target` where the page may leave several, once the
    page has sent its batch."""
    def found() -> list[dict]:
        return [row for row in _rows(ui, kind) if target in ("", row["target"])]

    until(found, what=f"the {kind} trace {target}", page=page)
    return found()[0]


@pytest.mark.parametrize(("opens", "meanwhile", "marked"), [
    ("visible", (), False), ("hidden", (), True), ("visible", ("hidden", "visible"), True)],
    ids=["in-front", "hidden", "hidden-in-between"])
def test_a_slow_request_leaves_a_row_that_says_whose_wait_it_was(ui, ui_page, opens, meanwhile,
                                                                 marked):
    """The row names the endpoint and not its query, which can carry what somebody typed, with the
    wait, the status and the open streams. A page's clock runs on while its tab is hidden, so such
    a wait is marked, also when the tab was back before the answer; a wait in front never is."""
    ui_page.add_init_script(VISIBILITY % opens)
    ui_page.clock.install()
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar", state="attached")
    with held_requests(ui_page, "**/api/stats**") as held:
        ui_page.evaluate("""() => { import('/static/data/api.js').then(
            (m) => m.api('/api/stats?window=7d').catch(() => {})); }""")
        until(lambda: held, what="the request", page=ui_page)
        for state in meanwhile:
            ui_page.evaluate("(s) => { window.__vis = s;"
                             " document.dispatchEvent(new Event('visibilitychange')); }", state)
        ui_page.clock.run_for(HELD_MS)
    elapse(ui_page, FLUSH_MS)
    row = _row(ui, ui_page, "slow", "/api/stats")
    assert "window=7d" not in json.dumps(row), row
    assert int(re.match(r"(\d+)ms, ", row["detail"])[1]) >= HELD_MS, row
    assert "status 200" in row["detail"] and "streams open" in row["detail"], row
    assert ("backgrounded (wall clock, not server time)" in row["detail"]) is marked, row


#: A resource entry of the shape the browser keeps, for the one request this test makes. MEASURED
#: 2027-01-02: a real fetch in a real page leaves a real entry (startTime 545.9, requestStart
#: 546.6, responseStart 618.2), but a row needs a wait over trace.js's 1000 ms floor, and BOTH ways
#: of producing one here — Playwright's mocked clock and holding the request on its route — leave
#: `getEntriesByType("resource")` empty for it. So the numbers are planted and what this proves is
#: the wiring and the arithmetic, never the browser's own measurement.
PLANTED_ENTRY = """(() => {
  const real = performance.getEntriesByType.bind(performance);
  performance.getEntriesByType = (kind) => kind === "resource"
    ? [{ name: "https://x/api/stats?window=7d", startTime: 1000,
         requestStart: 1700, responseStart: 1740, responseEnd: 1750 }]
    : real(kind);
})();"""


def test_a_slow_row_says_whether_the_wait_was_the_queue_or_the_server(ui, ui_page):
    """The wall time alone cannot tell a slow HANDLER from a request waiting for one of the
    browser's six connections, and the console's fifteen pollers make that wait real. Resource
    Timing splits it: before `requestStart` is queue and connection, `requestStart` to
    `responseStart` is the server. The entry is planted (see `PLANTED_ENTRY`), so this is the
    wiring and the arithmetic — 700 ms queued, 40 ms server — not the browser's own clock."""
    ui_page.clock.install()
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar", state="attached")
    ui_page.evaluate(PLANTED_ENTRY)   # after the clock, which installs a `performance` of its own
    with held_requests(ui_page, "**/api/stats**") as held:
        ui_page.evaluate("""() => { import('/static/data/api.js').then(
            (m) => m.api('/api/stats?window=7d').catch(() => {})); }""")
        until(lambda: held, what="the request", page=ui_page)
        ui_page.clock.run_for(HELD_MS)
    elapse(ui_page, FLUSH_MS)
    row = _row(ui, ui_page, "slow", "/api/stats")
    assert "queued 700ms, server 40ms" in row["detail"], row
    assert int(re.match(r"(\d+)ms, ", row["detail"])[1]) >= HELD_MS, row
    assert "status 200" in row["detail"] and "streams open" in row["detail"], row
    assert "window=7d" not in json.dumps(row), row      # the split never carries the query


def test_a_request_the_browser_kept_no_entry_for_still_leaves_its_row(ui, ui_page):
    """The entry buffer is finite and a cross-origin entry is opaque, so the split is sometimes
    unavailable — and a measurement that cannot be made must cost the row nothing it already had."""
    ui_page.add_init_script("performance.getEntriesByType = () => [];")
    ui_page.clock.install()
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar", state="attached")
    with held_requests(ui_page, "**/api/stats**") as held:
        ui_page.evaluate("""() => { import('/static/data/api.js').then(
            (m) => m.api('/api/stats?window=7d').catch(() => {})); }""")
        until(lambda: held, what="the request", page=ui_page)
        ui_page.clock.run_for(HELD_MS)
    elapse(ui_page, FLUSH_MS)
    detail = _row(ui, ui_page, "slow", "/api/stats")["detail"]
    assert "queued" not in detail, detail
    assert int(re.match(r"(\d+)ms, ", detail)[1]) >= HELD_MS, detail
    assert "status 200" in detail and "streams open" in detail, detail


def test_an_error_toast_leaves_a_row_and_an_ordinary_one_none(ui, ui_page):
    """What the reader was told went wrong is evidence once the toast is gone; a receipt is not."""
    ui_page.clock.install()
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar", state="attached")
    ui_page.evaluate("""async () => {
        const { toast, toastError } = await import('/static/lib/util.js');
        toast('saved it');
        toastError(new Error('the disk is full')); }""")
    elapse(ui_page, FLUSH_MS)
    row = _row(ui, ui_page, "error", "toast")
    assert row["detail"] == "the disk is full"
    assert [r["detail"] for r in _rows(ui, "error") if r["target"] == "toast"] == [row["detail"]]


def test_a_navigation_leaves_a_row_naming_the_page_it_drew(ui, ui_page):
    """Only the first page of a session has a browser load; every later one is timed until its
    content stands still."""
    ui_page.clock.install()
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar")
    ui_page.click("#nav a[href='#/routines']")
    ui_page.wait_for_selector("#view h1")
    for _ in range(2):                   # it settles, then its batch goes
        elapse(ui_page, FLUSH_MS)
    row = _row(ui, ui_page, "render")
    assert row["view"] == "routines", row
    assert 0 <= int(row["detail"].split("ms", 1)[0]) < 30_000, row


@pytest.mark.parametrize("opens", ["visible", "hidden"])
def test_a_page_load_leaves_a_row_with_its_milestones(ui, ui_page, opens):
    """The server's answer, the modules and the whole load are told apart. A browser puts off the
    `load` of a hidden tab until somebody looks at it, so that number would say how long the tab
    was away: it is left out, in words no reader of the numbers can take for one."""
    ui_page.add_init_script(VISIBILITY % opens)
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar", state="attached")
    detail = _row(ui, ui_page, "load")["detail"]
    assert "response " in detail, detail
    assert int(re.search(r"dom (\d+)ms", detail)[1]) > 0, detail
    took = re.search(r"load (\d+)ms", detail)
    if opens == "hidden":
        assert took is None and "load unavailable (backgrounded)" in detail, detail
    else:
        assert took and int(took[1]) < 120_000, detail


def test_two_clicks_keep_the_time_between_them(ui, ui_page):
    """Events are sent in batches, so each carries the time it HAPPENED: stamped on arrival, all of
    a batch would be one instant. One leaving page sends both clicks in one batch."""
    ui_page.clock.install()
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar")
    nav = ui_page.locator("#nav a[href='#/routines']")
    nav.click()
    ui_page.clock.run_for(HELD_MS)
    nav.click()                          # the same hash, so only the click is traced
    ui_page.evaluate("() => window.dispatchEvent(new Event('pagehide'))")

    def clicks() -> list[dict]:
        return [r for r in _rows(ui, "click") if r["target"] == "Routines"]

    until(lambda: len(clicks()) >= 2, what="both click traces", page=ui_page)
    first, second = clicks()[:2]
    assert first["ts_src"] == second["ts_src"] == "client", (first, second)
    assert first["received"] == second["received"], (first, second)
    gap = (dt.datetime.fromisoformat(second["ts"])
           - dt.datetime.fromisoformat(first["ts"])).total_seconds()
    assert HELD_MS / 1000 <= gap < 10, (gap, first, second)
