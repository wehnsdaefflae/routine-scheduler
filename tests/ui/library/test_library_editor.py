"""The Library's inline editor: which document it holds when two are asked for."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from ui_helpers import hold_requests, release

RULE_READ = re.compile(r"/api/library/rules/ask-policy$")


def test_a_slow_document_does_not_replace_the_one_opened_after_it(ui, ui_page):
    """The address and the editor must name one document: an edit saved under the wrong heading
    is written to the wrong file."""
    held = hold_requests(ui_page, RULE_READ)
    ui_page.goto(f"{ui.url}/#/library")
    ui_page.get_by_role("link", name="ask-policy", exact=True).click()
    ui_page.locator("[data-lib-expand]").click()
    ui_page.locator('a[href="#/library/util/dir-tree"]').click()
    heading = ui_page.locator("h2", has_text="util: dir-tree")
    expect(heading).to_be_visible()
    assert held, "the first document was never asked for"

    with ui_page.expect_response(RULE_READ):
        release(ui_page, RULE_READ, held)
    ui_page.wait_for_timeout(300)
    expect(heading).to_be_visible()
    expect(ui_page.locator("h2", has_text="rule: ask-policy")).to_have_count(0)
    assert "#/library/util/dir-tree" in ui_page.url
