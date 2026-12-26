"""Archiving a routine: the confirm names what the instance is left holding."""

from __future__ import annotations

import yaml
from playwright.sync_api import expect

from ui_helpers import visible_toast


def test_archiving_a_publisher_names_what_it_leaves_behind(ui, ui_page, make_routine):
    """Archiving cannot touch what a routine published outside its own directory, so it names what
    stays and who can take it down: said nowhere, a published page outlives its routine unnoticed
    (R1658)."""
    pub = make_routine(slug="hubpub")
    cfg = yaml.safe_load((pub / "routine.yaml").read_text(encoding="utf-8"))
    cfg["fs_write_roots"] = ["/srv/routine-web/sites/hubpub"]
    (pub / "routine.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")

    ui_page.goto(f"{ui.url}#/routine/hubpub")
    ui_page.wait_for_selector("h1:has-text('hubpub')")
    ui_page.get_by_label("more for this routine").click()
    ui_page.get_by_role("button", name="Archive this routine").click()
    ui_page.locator(".modal-overlay").get_by_role(
        "button", name="archive", exact=True).click()

    toast = visible_toast(ui_page)
    expect(toast).to_be_visible()
    expect(toast).to_contain_text("routine-web site")
    # WHERE it is, not merely that something is left: a residue nobody can find is a residue
    # nobody removes
    expect(toast).to_contain_text("/srv/routine-web/sites/hubpub")
    # and WHO can actually remove it. An archived routine holds no write path, so the line
    # names the OPERATOR: a routine slug here reads as "someone else will handle it", and
    # nothing ever does.
    expect(toast).to_contain_text("ask the operator to retire it")


def test_archiving_names_every_surface_it_leaves_behind(ui, ui_page):
    """`external_residue` is a LIST — one row per outside surface the routine published to, and
    the server's surface table is built to grow. The page toasted each row in turn into the one
    #toast element, so every row but the last was overwritten before anybody could read it."""
    residue = [{"surface": "routine-web site", "locator": "/srv/routine-web/sites/uir",
                "owner": "the operator", "note": ""},
               {"surface": "status page", "locator": "pages/uir/", "owner": "the operator",
                "note": ""}]
    ui_page.route("**/api/routines/uir/archive", lambda route: route.fulfill(
        json={"ok": True, "external_residue": residue, "lanes_left": []}))
    ui_page.goto(f"{ui.url}#/routine/uir")
    ui_page.get_by_label("more for this routine").click()
    ui_page.get_by_role("button", name="Archive this routine").click()
    ui_page.locator(".modal-overlay").get_by_role("button", name="archive", exact=True).click()
    toast = visible_toast(ui_page)
    expect(toast).to_contain_text("status page")
    expect(toast).to_contain_text("routine-web site")
