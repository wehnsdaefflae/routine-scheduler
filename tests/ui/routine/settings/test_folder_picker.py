"""Choosing a folder for a routine's file access."""

from __future__ import annotations

import re

import yaml
from playwright.sync_api import expect

from ui_helpers import picker_ready, unfold, until


def test_fs_root_directory_picker(ui, ui_page):
    """The fs-roots editor is a real directory picker: the old textarea is gone, and browsing
    to a server directory and selecting it adds it as a root — to the draft, saved by the
    page's one accept. The write list is named for what it grants: read-write roots."""
    ui_page.goto(f"{ui.url}#/routine/uir")
    unfold(ui_page)
    ui_page.wait_for_selector("h2:has-text('Filesystem roots')")
    # the free-text "one path per line" textarea is gone
    assert ui_page.locator("textarea[placeholder*='one path per line']").count() == 0
    roots = ui_page.locator("#sec-fs-roots + .panel")
    expect(roots.locator(".field > span")).to_have_text(["read-only roots", "read-write roots"])

    roots.locator("button:has-text('add directory')").first.click()
    picker = ui_page.locator(".dirpicker")
    picker_ready(picker)
    # jump to the fixture home and descend into its routines/ dir, then select it
    picker.locator("input.code").fill(str(ui.tmp))
    picker.get_by_role("button", name="go", exact=True).click()
    picker.locator(".dp-row", has_text="routines").click()
    picker.get_by_text("select this folder").click()

    expect(picker).to_have_count(0)   # modal closed
    row = ui_page.locator(".root-path")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("routines")
    ui_page.locator(".accept-bar [data-accept]").click()
    path = ui.routine_dir("uir") / "routine.yaml"
    until(lambda: any(str(p).endswith("/routines")
                      for p in yaml.safe_load(path.read_text(encoding="utf-8"))
                      .get("fs_read_roots") or []), what="the accepted read root")


def test_the_folder_picker_keeps_its_height_whatever_the_folder_holds(ui, ui_page):
    """A dialog that grows and shrinks with every folder moves its own buttons out from under
    the pointer. The list scrolls instead; the dialog stays where it opened."""
    for i in range(40):
        (ui.tmp / "many" / f"folder-{i:02d}").mkdir(parents=True)
    (ui.tmp / "few").mkdir()
    ui_page.goto(f"{ui.url}#/routine/uir")
    unfold(ui_page)
    ui_page.locator("#sec-fs-roots + .panel button:has-text('add directory')").first.click()
    picker = ui_page.locator(".dirpicker")
    listing = picker_ready(picker)
    heights = []
    for folder, rows in (("few", 1), ("many", 41)):
        picker.locator("input.code").fill(str(ui.tmp / folder))
        picker.get_by_role("button", name="go", exact=True).click()
        # the daemon answers with the RESOLVED path, which may sit behind a symlinked /tmp
        expect(picker.locator("input.code")).to_have_value(re.compile(f"/{folder}$"))
        expect(listing.locator(".dp-row")).to_have_count(rows)    # ".." and its folders
        heights.append((round(listing.bounding_box()["height"]),
                        round(picker.bounding_box()["height"])))
    assert heights[0] == heights[1], f"the picker changed size with its folder: {heights}"
    picker.get_by_role("button", name="cancel").click()
