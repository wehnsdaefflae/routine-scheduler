"""The run rail's SCRIPTS section (components/rail/scripts.js)."""

from __future__ import annotations

from playwright.sync_api import expect

from ui_helpers import open_rail

TS = "20261101-090000"

SECOND = '''# /// script
# dependencies = []
# ///
"""tidy-up — delete the temp files a run leaves behind.

usage:
  tidy-up [--dry-run]
uses: rsched-api
"""
print("ok")
'''


def test_the_run_page_names_the_routines_scripts(ui, ui_page):
    # the fixture routine already carries scripts/outcome.py (helpers.declare_outcome)
    (ui.routine_dir("uir") / "scripts" / "tidy_up.py").write_text(SECOND, encoding="utf-8")
    ui.seed_run("uir", TS, "finished", summary="done")

    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/run/uir:{TS}")
    open_rail(ui_page, "scripts")
    cap = ui_page.locator('.run-rail .rail-cap[data-rail="scripts"]')
    expect(cap).to_be_visible()
    outcome = ui_page.locator("[data-run-script='outcome']")
    tidy = ui_page.locator("[data-run-script='tidy_up']")
    expect(outcome).to_be_visible()
    expect(tidy).to_be_visible()
    expect(tidy).to_contain_text("tidy_up")
    expect(tidy).to_contain_text("delete the temp files a run leaves behind.")
    # the summary's leading "<name> —" is stripped: the name is already the heading above it
    assert "tidy-up —" not in tidy.inner_text()
    # what it takes of the scheduler is said for the one that declares it, and only there
    expect(tidy.locator("[data-script-uses]")).to_have_text("uses: rsched-api")
    expect(outcome.locator("[data-script-uses]")).to_have_count(0)
