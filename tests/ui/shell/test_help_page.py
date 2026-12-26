"""The Help page: an index of the guides beside the one that is open, and what stands there when
there is none."""

from __future__ import annotations

import json
import re

from playwright.sync_api import expect

from rsched.core.paths import atomic_write_json


def _index(ui_page, payload: dict) -> None:
    ui_page.route("**/docs/index.json", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps(payload)))


def _many(n: int) -> list[dict]:
    return [{"slug": f"guide-{i}", "title": f"Guide {i}"} for i in range(n)]


def test_before_the_first_build_of_the_guides_the_page_says_so(ui, ui_page):
    """A new instance is up before its documentation is generated, which is not an error."""
    ui_page.goto(f"{ui.url}/#/help")
    expect(ui_page.locator(".empty .t")).to_contain_text("documentation is still being generated")


def test_the_guides_the_server_built_are_listed_and_read(ui, ui_page):
    """The one test that reads them from the server's own directory: the index and the page in the
    frame are served by it."""
    (ui.docs / "guides").mkdir(parents=True)
    (ui.docs / "guides" / "getting-started.html").write_text("<h1>Start</h1>", encoding="utf-8")
    atomic_write_json(ui.docs / "index.json", {
        "version": "9.9.9", "stamp": "t",
        "guides": [{"slug": "getting-started", "title": "Getting started"}]})
    ui_page.goto(f"{ui.url}/#/help")
    expect(ui_page.locator(".help-entry", has_text="Getting started")).to_be_visible()
    expect(ui_page.frame_locator("iframe.help-frame").locator("h1")).to_have_text("Start")


def test_an_empty_set_of_guides_says_so_and_where_to_look(ui, ui_page):
    """A build without guides is named, with a link to the setting that settles it."""
    _index(ui_page, {"version": "0.0.0", "guides": []})
    ui_page.goto(f"{ui.url}/#/help")
    note = ui_page.locator("[data-no-guides]")
    expect(note).to_be_visible()
    expect(note).to_contain_text("No written guides are published")
    expect(note.get_by_role("link", name="Settings → Source")).to_have_attribute(
        "href", "#/settings?section=source")
    expect(ui_page.locator(".help-entry")).to_have_count(0)


def test_the_guides_stand_in_the_servers_order_and_the_first_is_open(ui, ui_page):
    """The frame takes the console's theme with it."""
    _index(ui_page, {"version": "0.0.0", "guides": [
        {"slug": "getting-started", "title": "Getting started"},
        {"slug": "authoring", "title": "Authoring"}]})
    ui_page.goto(f"{ui.url}/#/help")
    entries = ui_page.locator(".help-entry")
    expect(entries.first).to_have_text("Getting started")
    expect(entries).to_have_count(2)
    expect(ui_page.locator("[data-no-guides]")).to_have_count(0)
    expect(ui_page.locator(".help-frame")).to_have_attribute(
        "src", re.compile(r"^/docs/guides/getting-started\.html\?theme=\w+$"))


def test_three_dozen_guides_stay_an_index_beside_the_frame(ui, ui_page):
    """The index is a column that scrolls by itself, so the guide keeps the top of the page however
    many there are."""
    ui_page.set_viewport_size({"width": 1425, "height": 900})
    _index(ui_page, {"version": "0.0.0", "guides": _many(37)})
    ui_page.goto(f"{ui.url}/#/help")
    expect(ui_page.locator(".help-entry")).to_have_count(37)
    frame = ui_page.locator(".help-frame")
    expect(frame).to_be_in_viewport()
    index_box = ui_page.locator(".help-index").bounding_box()
    frame_box = frame.bounding_box()
    assert index_box["x"] + index_box["width"] <= frame_box["x"] + 1, (
        "the index is above the frame, not beside it")
    assert index_box["height"] < 800, (
        f"the index is {index_box['height']:.0f}px tall — it should scroll inside its column")


def test_opening_a_guide_lights_it_and_loads_it(ui, ui_page):
    """Its address names it, so a link to one guide opens that one."""
    _index(ui_page, {"version": "0.0.0", "guides": _many(6)})
    ui_page.goto(f"{ui.url}/#/help")
    ui_page.locator(".help-entry", has_text="Guide 4").click()
    ui_page.wait_for_url(f"{ui.url}/#/help/guide-4")
    expect(ui_page.locator(".help-entry.on")).to_have_text("Guide 4")
    expect(ui_page.locator(".help-frame")).to_have_attribute(
        "src", re.compile(r"^/docs/guides/guide-4\.html\?theme=\w+$"))
