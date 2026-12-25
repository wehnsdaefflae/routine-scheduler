"""The attention classes on the ROUTINES page (D304): the compact register of the same seven
classes, in the server's order, with the detail on the hover — on the CARD register (the `⋯`
menu's card view), and absent entirely for a routine whose last run held nothing for him. The
table the page opens on is the quiet register: a row's last run is its age, a word only when it
did not finish, and how many decisions wait on him; its classes are one click away.
"""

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


def test_the_table_row_stays_quiet_and_the_cards_carry_his_classes_in_order(ui, ui_page):
    _run_with_attention(ui, "uir", "20261101-160000")
    ui_page.goto(f"{ui.url}/#/routines")
    row = ui_page.locator("table.list tbody tr", has_text="Test uir")
    expect(row).to_contain_text("ago")                       # present first …
    expect(row.locator("[data-attention-compact]")).to_have_count(0)   # … then quiet

    _cards(ui_page)
    strip = ui_page.locator("[data-attention-compact]")
    expect(strip).to_have_count(1)
    marks = strip.locator(".att-mark").evaluate_all("ms => ms.map(m => m.dataset.attClass)")
    assert marks == sorted(marks), f"the server's order (a)…(g) was re-sorted: {marks}"
    assert "d" in marks and "e" in marks, marks


def test_the_card_register_carries_it_too(ui, ui_page):
    _run_with_attention(ui, "uir", "20261101-160000")
    ui_page.goto(f"{ui.url}/#/routines")
    _cards(ui_page)

    card = ui_page.locator(".card", has=ui_page.locator("[data-attention-compact]"))
    expect(card).to_have_count(1)
    assert card.locator(".att-mark").count() >= 2


def test_a_mark_carries_its_own_content_in_the_hover(ui, ui_page):
    """The row has space for a line, not a block — so his requirement that a row never be "an
    identifier pointing at content" is met by the title, which holds the detail the block shows.
    """
    _run_with_attention(ui, "uir", "20261101-160000")
    ui_page.goto(f"{ui.url}/#/routines")
    _cards(ui_page)

    goal = ui_page.locator('.att-mark[data-att-class="d"]')
    expect(goal).to_have_count(1)
    assert "digest-2026-w47.md" in (goal.get_attribute("title") or ""), \
        "the met goal's own evidence is not on the hover"
    expect(goal.locator(".att-mark-label")).to_have_text("goal")


def test_a_mark_opens_on_a_click_where_there_is_no_hover(ui, ui_page):
    """A mark holds two lines; the rest is a CLICK away, never only a hover, because a phone has
    none — his rule that a row is never an identifier pointing at content."""
    _run_with_attention(ui, "uir", "20261101-160000")
    ui_page.set_viewport_size({"width": 390, "height": 900})
    ui_page.goto(f"{ui.url}/#/routines")
    _cards(ui_page)

    goal = ui_page.locator('.att-mark[data-att-class="d"]').first
    expect(goal).to_be_visible()
    goal.click()
    expect(goal).to_have_class(re.compile(r"\bopen\b"))
    text = goal.locator(".att-mark-text")
    assert text.evaluate("t => t.scrollHeight <= t.clientHeight + 1"), "an opened mark is still cut"


def test_the_strip_sits_above_the_summary_on_the_card(ui, ui_page):
    """It is the first thing read in that corner of the card, which is what "lead with the
    classes, narrative below" means on a surface that has one line for each.
    """
    _run_with_attention(ui, "uir", "20261101-160000")
    ui_page.goto(f"{ui.url}/#/routines")
    _cards(ui_page)

    order = ui_page.locator(".lastrun").first.evaluate(
        "n => [...n.children].map(c => c.className)")
    i = next((k for k, c in enumerate(order) if "att-compact" in c), None)
    j = next((k for k, c in enumerate(order) if "lr-sum" in c), None)
    assert i is not None and j is not None, order
    assert i < j, f"the strip is below the summary: {order}"


def test_no_mark_is_cut_off_at_phone_width(ui, ui_page):
    """On a phone there is no hover, so a truncated mark puts its content out of reach entirely —
    which is exactly what his "never an identifier pointing at content" forbids; the text wraps
    instead, and this measures the text node rather than trusting the screenshot (F990).
    """
    _run_with_attention(ui, "uir", "20261101-160000")
    ui_page.goto(f"{ui.url}/#/routines")
    _cards(ui_page)
    ui_page.wait_for_selector("[data-attention-compact]")
    ui_page.set_viewport_size({"width": 390, "height": 900})

    cut = ui_page.locator(".att-mark .att-mark-text").evaluate_all(
        "ts => ts.filter(t => t.scrollWidth > t.clientWidth + 1).map(t => t.textContent)")
    assert not cut, f"a mark's own content is cut off where there is no hover to recover it: {cut}"


def test_a_routine_with_nothing_for_him_draws_no_strip(ui, ui_page):
    """Present first, absent second: the rows must be on the page before their absence of a
    strip means anything (docs/testing.md).
    """
    ui.seed_run("uir", "20261101-160000", "finished", summary="nothing of note")
    ui_page.goto(f"{ui.url}/#/routines")
    _cards(ui_page)

    expect(ui_page.locator(".card", has_text="Test uir")).to_be_visible()
    expect(ui_page.locator("[data-attention-compact]")).to_have_count(0)
