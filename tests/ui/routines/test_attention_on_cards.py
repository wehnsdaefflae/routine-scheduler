"""What a routine's last run left for its reader, as short marks on its card: in the server's
order, the detail one hover or click away, and nothing at all for a run that left nothing."""

from __future__ import annotations

import json
import re

from playwright.sync_api import expect

from rsched.core.paths import atomic_write_json
from ui_helpers import open_menu


def _run_with_attention(ui, slug: str, ts: str) -> None:
    """A finished run carrying a met goal, a partial finish and a health event."""
    run_dir = ui.seed_run(slug, ts, "finished", summary="the digest went out")
    status = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
    status.update({
        "outcome": "partial",
        "goals": [{"id": "b1", "text": "the weekly digest is published",
                   "status": "met", "evidence": "artifacts/digest-2026-w47.md, 1.4 kB"}],
    })
    atomic_write_json(run_dir / "status.json", status)
    stream = ui.routines / ".control" / "health-events.jsonl"
    stream.parent.mkdir(parents=True, exist_ok=True)
    stream.write_text(json.dumps({"run_id": f"{slug}:{ts}", "event": "endpoint_down",
                                  "detail": "the mail endpoint refused twice"}) + "\n",
                      encoding="utf-8")


def _cards(page) -> None:
    """Switch to the card register through the page's `⋯` menu; the page opens on the TABLE."""
    open_menu(page)
    page.get_by_role("button", name="card view").click()
    expect(page.locator(".card").first).to_be_visible()


def test_a_card_leads_with_the_marks_of_its_last_run_and_the_table_stays_quiet(ui, ui_page):
    """The table is the quiet register: a row's last run is its age. The card carries the marks in
    the server's order, above the summary, and each holds its own detail on the hover: a mark is
    never just a pointer at content elsewhere."""
    _run_with_attention(ui, "uir", "20261101-160000")
    ui_page.goto(f"{ui.url}/#/routines")
    row = ui_page.locator("table.list tbody tr", has_text="Test uir")
    expect(row).to_contain_text("ago")                       # present first …
    expect(row.locator("[data-attention-compact]")).to_have_count(0)   # … then quiet

    _cards(ui_page)
    strip = ui_page.locator(".card [data-attention-compact]")
    expect(strip).to_have_count(1)
    marks = strip.locator(".att-mark").evaluate_all("ms => ms.map(m => m.dataset.attClass)")
    assert marks == sorted(marks), f"the server's order (a)…(g) was re-sorted: {marks}"
    assert "d" in marks and "e" in marks, marks

    goal = strip.locator('.att-mark[data-att-class="d"]')
    expect(goal).to_have_count(1)
    expect(goal).to_have_attribute("title", re.compile(r"digest-2026-w47\.md"))
    expect(goal.locator(".att-mark-label")).to_have_text("goal")

    order = ui_page.locator(".lastrun").first.evaluate("n => [...n.children].map(c => c.className)")
    at = {part: next((k for k, c in enumerate(order) if part in c), None)
          for part in ("att-compact", "lr-sum")}
    assert None not in at.values(), order
    assert at["att-compact"] < at["lr-sum"], f"the marks are below the summary: {order}"


def test_a_mark_is_whole_on_a_phone_and_opens_on_a_click(ui, ui_page):
    """A phone has no hover, so a truncated mark puts its content out of reach: the text wraps to
    two lines, measured on the text itself and not on its box, and a click shows the rest (F990)."""
    _run_with_attention(ui, "uir", "20261101-160000")
    ui_page.set_viewport_size({"width": 390, "height": 900})
    ui_page.goto(f"{ui.url}/#/routines")
    _cards(ui_page)

    texts = ui_page.locator(".att-mark .att-mark-text")
    expect(texts.first).to_be_visible()
    cut = texts.evaluate_all(
        "ts => ts.filter(t => t.scrollWidth > t.clientWidth + 1).map(t => t.textContent)")
    assert not cut, f"a mark's own content is cut off where there is no hover to recover it: {cut}"

    goal = ui_page.locator('.att-mark[data-att-class="d"]').first
    goal.click()
    expect(goal).to_have_class(re.compile(r"\bopen\b"))
    assert goal.locator(".att-mark-text").evaluate(
        "t => t.scrollHeight <= t.clientHeight + 1"), "an opened mark is still cut"


def test_a_routine_with_nothing_for_its_reader_draws_no_marks(ui, ui_page):
    """The card is on the page before its lack of marks means anything."""
    ui.seed_run("uir", "20261101-160000", "finished", summary="nothing of note")
    ui_page.goto(f"{ui.url}/#/routines")
    _cards(ui_page)

    expect(ui_page.locator(".card", has_text="Test uir")).to_be_visible()
    expect(ui_page.locator("[data-attention-compact]")).to_have_count(0)
