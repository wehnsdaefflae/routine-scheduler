"""The recipe files on the routine page: the editor holds the file picked last, writes only to its
own page, and saves once a press."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from ui_helpers import (
    held_requests,
    round_trip,
    unfold,
    until,
    visible_toast,
)


def _recipe_with_a_stage(ui) -> None:
    stages = ui.routine_dir("uir") / "stages"
    stages.mkdir()
    (stages / "gather.md").write_text("# Gather\n\nthe stage body\n", encoding="utf-8")


def test_a_slow_recipe_file_never_lands_over_the_one_picked_after_it(ui, ui_page):
    """The editor shows the file picked last, however late an earlier one's answer comes: painted
    over it, main.md would sit under a tree and an address that name the stage, and a save would
    write the file nobody is looking at."""
    _recipe_with_a_stage(ui)
    with held_requests(ui_page, re.compile(r"/api/routines/uir/file\?.*path=main\.md")) as held:
        ui_page.goto(f"{ui.url}#/routine/uir")
        unfold(ui_page)
        nav = ui_page.locator(".recipe-navcol")
        nav.locator(".rn-file", has_text="main").click()
        until(lambda: held, what="the held main.md read", page=ui_page)
        nav.locator(".rn-file", has_text="gather").click()
        pane = ui_page.locator(".recipe-editorcol .ref-tag")
        expect(pane).to_have_text("stages/gather.md")

    round_trip(ui_page)
    assert pane.inner_text() == "stages/gather.md", "a stale read painted over the newer pick"
    assert "file=stages%2Fgather.md" in ui_page.url, ui_page.url
    expect(nav.locator(".rn-file.active")).to_contain_text("gather")


def test_a_recipe_file_that_lands_after_leaving_the_page_leaves_the_url_alone(ui, ui_page):
    """A recipe file still being read when the reader moves on must not write `file=` into the
    address of the page they moved to."""
    _recipe_with_a_stage(ui)
    pattern = "**/api/routines/uir/file?*"
    with held_requests(ui_page, pattern) as held:
        ui_page.goto(f"{ui.url}#/routine/uir")
        unfold(ui_page)
        ui_page.locator(".recipe-navcol .rn-file", has_text="gather").click()
        until(lambda: held, what="the held recipe read", page=ui_page)
        ui_page.evaluate("() => { location.hash = '#/routines'; }")
        expect(ui_page.locator(".recipe-navcol")).to_have_count(0)
    round_trip(ui_page)
    assert ui_page.evaluate("() => location.hash") == "#/routines"


def test_a_recipe_save_is_one_request_however_often_it_is_pressed(ui, ui_page):
    """The save button rests while its write is out, so a second press sends nothing, and works
    again once it has settled."""
    with held_requests(ui_page, "**/api/routines/uir/file",
                       method="PUT") as puts:
        ui_page.goto(f"{ui.url}#/routine/uir")
        unfold(ui_page)
        ui_page.locator(".recipe-navcol .rn-file", has_text="main").click()
        ui_page.locator(".recipe-editorcol textarea").fill("# Main\n\nrevised\n")
        save = ui_page.locator(".recipe-editorcol button", has_text="save")
        save.click()
        until(lambda: puts, what="the save's PUT", page=ui_page)
        expect(save).to_be_disabled()              # a second press cannot send a second write
    expect(visible_toast(ui_page)).to_contain_text("main.md saved")
    expect(save).to_be_enabled()
    round_trip(ui_page)
    assert len(puts) == 1
