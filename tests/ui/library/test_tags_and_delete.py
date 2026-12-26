"""The Library's tag filter and its delete buttons."""

from __future__ import annotations

from playwright.sync_api import expect

from ui_helpers import (
    confirm_modal,
)


def test_library_tag_autosuggest_filters(ui, ui_page):
    """One autosuggest input filters the library: a tag committed narrows the sections, shows as a
    chip and stays in the address; removing the chip restores the list."""
    ui_page.goto(f"{ui.url}/#/library")
    inp = ui_page.locator("[data-tag-filter]")
    expect(inp).to_be_visible()
    total = ui_page.locator("table.list tr").count()
    tag = ui_page.locator("#lib-tag-suggest option").first.get_attribute("value")
    inp.fill(tag)
    inp.press("Enter")
    expect(ui_page.locator(".filterbar .tag.on", has_text=tag)).to_be_visible()
    assert f"tags={tag}" in ui_page.url
    assert ui_page.locator("table.list tr").count() < total, \
        "committing a tag should narrow the sections"
    # free text that is no tag never filters
    inp.fill("no-such-tag-xyz")
    inp.press("Enter")
    assert "no-such-tag-xyz" not in ui_page.url
    # removing the chip restores the full list
    ui_page.locator(".filterbar .tag.on", has_text=tag).click()
    deadline = total
    expect(inp).to_have_attribute("placeholder", "filter by tag…")
    assert ui_page.locator("table.list tr").count() == deadline


def test_library_delete_flows(ui, ui_page):
    ui_page.goto(f"{ui.url}/#/library")
    editor_panel = ui_page.locator(
        ".panel", has=ui_page.get_by_role("button", name="save + commit"))

    # a rule deletes through the themed dialog; the reload lands on the bare list
    ui_page.get_by_role("link", name="ask-policy", exact=True).click()
    editor_panel.get_by_role("button", name="delete").click()
    confirm_modal(ui_page, "delete")
    expect(ui_page.get_by_role("link", name="ask-policy", exact=True)).to_have_count(0)
    assert not (ui.tmp / "library" / "rules" / "ask-policy.md").exists()
    assert "#/library" in ui_page.url and "rule/" not in ui_page.url

    # a util deletes the same way (whole dir, git-recoverable)
    ui_page.get_by_role("link", name="dir-tree", exact=True).click()
    editor_panel.get_by_role("button", name="delete").click()
    confirm_modal(ui_page, "delete")
    expect(ui_page.get_by_role("link", name="dir-tree", exact=True)).to_have_count(0)
    assert not (ui.tmp / "library" / "utils" / "dir-tree").exists()

    # a permission opens WITHOUT any delete affordance
    ui_page.get_by_role("link", name="scheduling", exact=True).click()
    expect(editor_panel.get_by_role("button", name="save + commit")).to_be_visible()
    expect(editor_panel.get_by_role("button", name="delete")).to_have_count(0)

    # converse: editable, NOT deletable — every conversation is materialized from it BY SLUG,
    # so losing it breaks conversation creation. Its sibling workflows delete normally.
    ui_page.goto(f"{ui.url}/#/library/workflow/converse")
    expect(editor_panel.get_by_role("button", name="save + commit")).to_be_visible()
    expect(editor_panel.get_by_role("button", name="delete")).to_have_count(0)
    ui_page.goto(f"{ui.url}/#/library/workflow/general-task")
    expect(editor_panel.get_by_role("button", name="delete")).to_be_visible()
