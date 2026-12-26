"""An image the run looked at is shown to the person who reads the transcript: the file under the
action, and in the result what was read off it, or where that reading is."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from transcript_page import PNG, action, mount, observation
from viewports import PHONE

DESKTOP = {"width": 1280, "height": 900}
FILES = "/api/conversations/x/file?path="


def _looked(ui, page, *files: dict, live: bool = True, **asked):
    """A turn that looked at `files`, every one of them served as a picture."""
    page.route("**/api/conversations/x/file**", lambda route: route.fulfill(
        status=200, content_type="image/png", body=PNG))
    asked = asked or {"path": files[0]["path"]}
    return mount(ui, page, [
        action(2, {"kind": "view_image", "name": None, **asked}),
        observation(2, {"kind": "view_image", "files": list(files)})],
        live=live, files=FILES).locator(".turn")


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_the_picture_stands_under_the_action_with_a_pointer_to_its_reading(
        ui, ui_page, viewport):
    """Shown to the model directly, so the reading is the NEXT turn: the row says that and points
    there, in the open and not in the fold, and never shows prose nobody read off the image. The
    picture is loaded through the route that asks for the token, and is not wider than the page."""
    ui_page.set_viewport_size(viewport)
    row = _looked(ui, ui_page, {"path": "state/formation.png", "media_type": "image/png",
                                "native": True})
    act, fold = row.locator("> .act"), row.locator(".obs-collapse")
    expect(act).to_contain_text("state/formation.png")
    thumb = act.locator("img.att-thumb")
    expect(thumb).to_be_visible()
    assert thumb.evaluate("el => [el.src.startsWith('blob:'), el.naturalWidth]") == [True, 1]
    assert fold.evaluate("el => el.open") is False
    expect(fold.locator("img.att-thumb")).to_have_count(0)
    expect(fold).to_contain_text("state/formation.png")
    expect(fold).not_to_contain_text('"files"')
    expect(fold).not_to_contain_text("look at it now")
    pointer = row.locator(".obs-answer-link")
    expect(pointer).to_be_visible()
    assert pointer.evaluate("el => !el.closest('details')"), "the pointer is inside a fold"
    expect(pointer).to_contain_text("shown directly to the model")
    expect(pointer).to_contain_text("turn 3")
    expect(pointer).to_have_attribute("data-turn-link", "3")
    assert ui_page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0


def test_a_batch_names_and_shows_each_of_its_files(ui, ui_page):
    """An action over several files has no single path, and must not show an empty line for it."""
    paths = ["state/left.png", "state/right.png"]
    act = _looked(ui, ui_page, *({"path": p, "native": True} for p in paths),
                  paths=paths).locator("> .act")
    for path in paths:
        expect(act).to_contain_text(path)
    expect(act.locator("img.att-thumb")).to_have_count(2)


def test_a_description_is_the_answer_where_a_util_read_the_image(ui, ui_page):
    """A model that takes text alone was given these words, so they are the answer, beside the
    picture and with no pointer to a later turn."""
    said = "a seat map: window seats 11A and 12A are free"
    row = _looked(ui, ui_page, {"path": "state/seatmap.png", "via": "vision-util", "text": said})
    expect(row.locator(".obs-collapse")).to_contain_text(said)
    expect(row.locator("img.att-thumb")).to_be_visible()
    expect(row.locator(".obs-answer-link")).to_have_count(0)


def test_an_image_that_could_not_be_read_says_so(ui, ui_page):
    """Nothing was shown, so there is no reading to point at, and a frame for a file that cannot be
    served would stay broken."""
    ui_page.route("**/api/conversations/x/file**", lambda route: route.fulfill(status=404))
    row = mount(ui, ui_page, [
        action(2, {"kind": "view_image", "name": None, "path": "state/gone.png"}),
        observation(2, {"kind": "view_image", "files": [
            {"path": "state/gone.png", "error": "no such file"}]})], files=FILES).locator(".turn")
    expect(row).to_contain_text("no such file")
    expect(row.locator(".obs-answer-link")).to_have_count(0)
    expect(row.locator("img.att-thumb")).to_have_count(0)
