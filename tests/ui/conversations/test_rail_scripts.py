"""The rail lists the scripts a conversation keeps for itself, on its own page and on the page of
one of its runs, and shows no empty section (components/rail/scripts.js)."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from ui_helpers import open_rail, round_trip, start_conversation
from viewports import WIDE

SCRIPT = '"""profile-dir — size a directory tree.\n\nusage:\n  profile-dir <path>\n"""\n'


def _keep_script(conv_dir):
    (conv_dir / "scripts").mkdir(exist_ok=True)
    (conv_dir / "scripts" / "profile_dir.py").write_text(SCRIPT, encoding="utf-8")


def test_the_conversation_view_names_its_scripts(ui, ui_page):
    """Each by its name, with its one-line purpose, which does not repeat the name."""
    ui_page.set_viewport_size(WIDE)
    _slug, conv_dir = start_conversation(ui, ui_page, "Size my photo folders.")
    _keep_script(conv_dir)
    ui_page.reload()
    row = ui_page.locator("[data-run-script='profile_dir']")
    expect(row).to_be_visible()
    expect(row).to_contain_text("size a directory tree.")
    assert "profile-dir —" not in row.inner_text()   # the name is the heading already
    expect(ui_page.locator('.rail-cap[data-rail="scripts"]')).to_be_visible()


def test_a_conversation_without_scripts_gains_no_section(ui, ui_page):
    """Read after the one scripts read has been answered: an absence asked before it proves nothing.
    """
    ui_page.set_viewport_size(WIDE)
    with ui_page.expect_response(re.compile(r"/scripts$")):
        start_conversation(ui, ui_page, "Just chat.")
    round_trip(ui_page)
    expect(ui_page.locator(".rail-cap").first).to_be_visible()
    expect(ui_page.locator('.rail-cap[data-rail="scripts"]')).to_have_count(0)


def test_a_conversation_run_page_names_its_scripts(ui, ui_page):
    """A reply's run page is another view, with the same section."""
    ui_page.set_viewport_size(WIDE)
    slug, conv_dir = start_conversation(ui, ui_page, "Size my photo folders.")
    _keep_script(conv_dir)
    ui.seed_run(slug, "20261105-090000", "finished", summary="done", home=ui.conversations)
    ui_page.goto(f"{ui.url}/#/run/{slug}:20261105-090000")
    open_rail(ui_page, "scripts")
    expect(ui_page.locator(".run-rail [data-run-script='profile_dir']")).to_be_visible()
