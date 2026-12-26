"""An item's own prose on the pages that show it: markdown is drawn as elements, and the ids it
names are links that land on the card they name."""

from __future__ import annotations

from playwright.sync_api import expect

import ui_helpers as helpers


def test_item_refs_link_and_flash(ui, ui_page):
    """D[n]/F[n] mentions in the audit report are hyperlinks to the item card they reference;
    following one lands on (and flashes) that card, and the Decisions page's meta items
    carry the same links."""
    import re

    report = {
        "generated": "2026-07-16T20:00:00+00:00",
        "summary": "F1 is carried this run; D1 awaits you.",
        "findings": [{"id": "F1", "severity": "info", "title": "Watch item",
                      "status": "open", "detail": "Blocked on D1."}],
        "decisions": [{"id": "D1", "status": "open", "title": "Pick a path",
                       "detail": "See F1 for the evidence.",
                       "options": ["do it", "leave as-is"]}],
    }
    helpers.seed_report(ui.routines, report)   # file AND stream, as a live instance has it

    ui_page.goto(f"{ui.url}/#/messages?type=all")
    # the last pass's summary is a labelled disclosure (open by default) and `data-report-summary`
    # is its stable hook — the prose inside it is not the panel element itself
    link = ui_page.locator("[data-report-summary] a.ref-link", has_text="D1")
    expect(link).to_have_attribute("href", "#/messages?focus=D1")
    expect(ui_page.locator("#ref-F1")).to_be_visible()      # findings AND decisions get cards
    expect(ui_page.locator("#ref-D1")).to_contain_text("Pick a path")
    link.click()                                            # follow the ref → land + flash
    expect(ui_page.locator("#ref-D1")).to_have_class(re.compile(r"ref-flash"))

    ui_page.goto(f"{ui.url}/#/questions")                   # the same ids link from the inbox
    card = ui_page.locator(".question-item", has_text="Pick a path")
    flink = card.locator("a.ref-link", has_text="F1")
    expect(flink).to_have_attribute("href", "#/messages?focus=F1")


def test_decision_detail_renders_markdown(ui, ui_page):
    """A report decision's detail is markdown, block structure included, so the Decisions page
    draws it as elements: read as literal text, its lists and tables are noise."""
    rdir = ui.routines / "self-audit"
    (rdir / "audit").mkdir(parents=True)
    report = {
        "generated": "2026-07-16T20:00:00+00:00",
        "summary": "one open decision.",
        "findings": [],
        "decisions": [{
            "id": "D9", "status": "open", "title": "Adopt the `snapshot` guard",
            "detail": ("Two independent options:\n\n"
                       "- keep `write_util_stats_snapshot` as-is\n"
                       "- add a `log.warning` breadcrumb\n"),
            "options": ["do it", "leave as-is"]}],
    }
    helpers.seed_report(ui.routines, report)

    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item", has_text="Adopt the")
    # the bullet list in `detail` renders as a real <li>, not literal "- add …"
    expect(card.locator("li", has_text="breadcrumb")).to_be_visible()
    # inline `code` spans render as <code>, not literal backticks
    expect(card.locator("code", has_text="log.warning")).to_be_visible()
    # and the raw list marker is gone from the visible text
    assert "- keep" not in card.inner_text()


def test_item_detail_renders_markdown(ui, ui_page):
    """The Messages page draws an item's detail and the report's summary as markdown, and the ids
    named in them are still links once they have been through it."""

    rdir = ui.routines / "self-audit"
    (rdir / "audit").mkdir(parents=True)
    report = {
        "generated": "2026-07-16T20:00:00+00:00",
        "summary": "Carrying F2; D2 is settled.",
        "findings": [{
            "id": "F2", "severity": "improvement", "title": "Render `detail` as markdown",
            "status": "open",
            "detail": ("The Audit view rendered prose flat. Now:\n\n"
                       "- lists become real items\n"
                       "- inline `code` renders\n")}],
        "decisions": [{
            "id": "D2", "status": "open", "title": "Ship the md() fix",
            "detail": ("Two options:\n\n"
                       "- apply the `md()` render (see F2)\n"
                       "- leave as-is\n"),
            "options": ["apply", "leave as-is"]}],
    }
    helpers.seed_report(ui.routines, report)

    ui_page.goto(f"{ui.url}/#/messages?type=all")
    fcard = ui_page.locator("#ref-F2")
    # the finding's bullet list renders as real <li>, not literal "- lists become …"
    expect(fcard.locator("li", has_text="lists become real")).to_be_visible()
    expect(fcard.locator("code", has_text="code")).to_be_visible()
    assert "- lists become" not in fcard.inner_text()
    # decision detail renders markdown too, and a D-ref inside md() prose still linkifies
    dcard = ui_page.locator("#ref-D2")
    expect(dcard.locator("li", has_text="apply the")).to_be_visible()
    expect(dcard.locator("code", has_text="md()")).to_be_visible()
    # (scoped to .md: the card also carries a compact "refers to" index of the same ids)
    expect(dcard.locator(".md a.ref-link", has_text="F2")).to_have_attribute(
        "href", "#/messages?focus=F2")
