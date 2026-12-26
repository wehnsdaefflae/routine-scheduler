"""A question is block prose where it is answered, and a one-line preview where it is only
announced."""

from __future__ import annotations

from playwright.sync_api import expect

from viewports import WIDE

QUESTION = """Straight answer: yes, but here is the honest whole of it.

**17 applications have actually gone out**, and I owe you the uncomfortable half:

| fact | number |
|---|---|
| sent | 17 |
| won | 0 |

I built `job_reply.py` to post the reply once you approve the exact text.

What do you want me to do about the send gap?"""


def _seed(ui, page) -> None:
    ui.seed_question("uir", "q-table", QUESTION, options=["Draft the reply now", "Drop it"],
                     default="Proceed with today's radar")
    page.set_viewport_size(WIDE)


def test_a_questions_table_renders_as_a_table_on_the_decisions_page(ui, ui_page):
    """The operator reads the whole of it before deciding, so a table is a table and not lines of
    pipes, on the card that carries the answer box."""
    _seed(ui, ui_page)
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item").first
    expect(card).to_be_visible()

    table = card.locator("table")
    expect(table).to_be_visible()
    expect(table.locator("th").first).to_have_text("fact")
    expect(table.locator("td")).to_contain_text(["sent", "17", "won", "0"])

    body = card.inner_text()
    assert "|---|" not in body                      # the separator row is consumed
    assert "| sent | 17 |" not in body              # …and so is every data row
    assert "**17 applications" not in body          # bold rendered, not literal
    expect(card.locator("textarea")).to_be_visible()    # …on the card that carries the answer box


def test_the_routine_page_strip_previews_one_line_and_does_not_break_the_row(ui, ui_page):
    """A block body cannot sit in a row beside a button, and the full text is one click away."""
    _seed(ui, ui_page)
    ui_page.goto(f"{ui.url}/#/routine/uir")
    row = ui_page.locator("[data-open-decisions] .row.spread").first
    expect(row).to_be_visible()
    text = row.inner_text()
    assert "Straight answer" in text                # the first line
    assert "| sent | 17 |" not in text              # never the raw table
    assert row.locator("table").count() == 0        # and no block inside the row
