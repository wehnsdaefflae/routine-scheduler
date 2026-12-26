"""Every side column of the console is resized by dragging its border and hidden by a click on it:
the width is remembered, the content takes what the column gives up, and a layout without the border
shows the column again, since nothing there could bring it back."""

from __future__ import annotations

from playwright.sync_api import expect

from ui_helpers import start_conversation, unfold


def _root_var(ui_page, name: str) -> str:
    return ui_page.evaluate(
        f"() => getComputedStyle(document.documentElement).getPropertyValue('{name}').trim()")


def _drag(page, grip, by: int) -> None:
    """Drag a column's border sideways; the grip runs the height of a page, so it is taken near its
    visible top."""
    grip.scroll_into_view_if_needed()
    box = grip.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + min(box["height"] / 2, 200)
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + by, y, steps=8)
    page.mouse.up()


def _stored(page, name: str) -> str | None:
    return page.evaluate("(k) => localStorage.getItem(k)", f"rsched_sb_{name}")


def test_the_nav_rail_can_be_dragged_wider_and_the_width_persists(ui, ui_page):
    """A reload draws the rail at the width it was left at."""
    ui_page.set_viewport_size({"width": 1400, "height": 900})
    ui_page.goto(f"{ui.url}/#/routines")
    grip = ui_page.locator(".sb-grip.rail")
    expect(grip).to_be_visible()
    assert _root_var(ui_page, "--rail-w-set") == "212px"      # the shipped default

    _drag(ui_page, grip, 70)
    set_w = int(_root_var(ui_page, "--rail-w-set").replace("px", ""))
    assert 260 <= set_w <= 300, set_w                         # ~212 + 70, clamped to max 340
    saved = _stored(ui_page, "rail_w")
    assert saved and abs(int(saved) - set_w) <= 1, saved
    ui_page.reload()
    expect(ui_page.locator(".sb-grip.rail")).to_be_visible()
    assert _root_var(ui_page, "--rail-w-set") == f"{saved}px"


def test_clicking_the_grip_hides_then_shows_the_nav_rail(ui, ui_page):
    """The grip stays where the rail was, as the way back, and the choice is remembered."""
    ui_page.set_viewport_size({"width": 1400, "height": 900})
    ui_page.goto(f"{ui.url}/#/routines")
    grip = ui_page.locator(".sb-grip.rail")
    expect(grip).to_be_visible()
    assert _root_var(ui_page, "--rail-w") != "0px"            # visible to begin with

    grip.click()                                             # a click (no drag) hides the rail
    assert ui_page.evaluate(
        "() => document.documentElement.classList.contains('sb-hidden-rail')") is True
    assert _root_var(ui_page, "--rail-w") == "0px"           # the workspace reclaims the width
    assert _stored(ui_page, "rail_hidden") == "1"
    expect(grip).to_be_visible()

    grip.click()                                            # click again shows it
    assert ui_page.evaluate(
        "() => document.documentElement.classList.contains('sb-hidden-rail')") is False
    assert _root_var(ui_page, "--rail-w") != "0px"
    assert _stored(ui_page, "rail_hidden") == "0"


def test_the_recipe_file_tree_resizes_hides_and_leaves_the_gutter_alone(ui, ui_page):
    """The grip adds no gap of its own between the tree and the editor, and where the tree stacks
    above the editor it is shown even if it was hidden while wide."""
    ui_page.set_viewport_size({"width": 1400, "height": 900})
    ui_page.goto(f"{ui.url}/#/routine/uir")
    unfold(ui_page)
    grip = ui_page.locator(".sb-grip.pagenav")
    expect(grip).to_be_visible()
    navcol = ui_page.locator(".recipe-navcol")
    expect(navcol).to_be_visible()
    assert _root_var(ui_page, "--pagenav-w") == "236px"        # the shipped default

    gutter = ui_page.evaluate(
        "() => Math.round(document.querySelector('.recipe-editorcol').getBoundingClientRect().left"
        " - document.querySelector('.recipe-navcol').getBoundingClientRect().right)")
    assert gutter == 14, gutter

    _drag(ui_page, grip, 60)
    set_w = int(_root_var(ui_page, "--pagenav-w-set").replace("px", ""))
    assert 280 <= set_w <= 310, set_w                          # ~236 + 60
    assert int(_stored(ui_page, "pagenav_w")) == set_w

    grip.click()                                               # a click hides the column
    expect(navcol).to_be_hidden()
    expect(grip).to_be_visible()                               # ...and stays the re-show target
    assert _stored(ui_page, "pagenav_hidden") == "1"

    ui_page.set_viewport_size({"width": 700, "height": 900})
    expect(grip).to_be_hidden()
    expect(navcol).to_be_visible()

    ui_page.set_viewport_size({"width": 1400, "height": 900})
    grip.click()                                               # click again shows it
    expect(navcol).to_be_visible()


def _open_conversation(ui, ui_page):
    """One open conversation: the list alone has no right rail."""
    start_conversation(ui, ui_page, "Resize my rails.")


def test_both_conversation_rails_resize_and_hide_independently(ui, ui_page):
    """Three layouts: both rails with a grip, the right one alone with its own, and a phone's stack
    with neither, where a rail hidden while wide comes back."""
    ui_page.set_viewport_size({"width": 1500, "height": 900})   # the grid mode (1100-1899)
    _open_conversation(ui, ui_page)
    left, right = ui_page.locator(".sb-grip.runrail-l"), ui_page.locator(".sb-grip.runrail-r")
    expect(left).to_be_visible()
    assert _root_var(ui_page, "--runrail-l-w") == "218px"       # the grid-mode defaults
    assert _root_var(ui_page, "--runrail-r-w") == "280px"

    _drag(ui_page, left, 50)
    l_w = int(_root_var(ui_page, "--runrail-l-w").replace("px", ""))
    assert 255 <= l_w <= 285, l_w
    assert _root_var(ui_page, "--runrail-r-w") == "280px"       # the other rail is untouched

    left.click()                                                # hide the left rail only
    assert _root_var(ui_page, "--runrail-l-w") == "0px"
    assert _root_var(ui_page, "--runrail-r-w") == "280px"
    expect(left).to_be_visible()                                # collapses AROUND its grip
    expect(ui_page.locator(".run-rail.left > summary")).to_be_hidden()

    ui_page.set_viewport_size({"width": 900, "height": 900})
    expect(left).to_be_hidden()
    expect(right).to_be_visible()
    expect(ui_page.locator(".run-rail.left")).to_be_visible()
    ui_page.set_viewport_size({"width": 700, "height": 900})
    expect(right).to_be_hidden()
    expect(ui_page.locator(".run-rail.left")).to_be_visible()


def test_a_dragged_rail_width_drives_the_content_column_at_every_wide_width(ui, ui_page):
    """One grid at every width that has columns: the content takes exactly what the rails leave, at
    the widest screen too, and gets the column of a rail that is hidden (D125)."""
    ui_page.set_viewport_size({"width": 1500, "height": 900})
    _open_conversation(ui, ui_page)
    grip = ui_page.locator(".sb-grip.runrail-r")
    expect(grip).to_be_visible()
    ui_page.evaluate("() => localStorage.setItem('rsched_sb_runrail-right_w', '300')")
    ui_page.reload()
    expect(ui_page.locator(".sb-grip.runrail-r")).to_be_visible()
    assert _root_var(ui_page, "--runrail-r-w") == "300px"

    def widths():
        return ui_page.evaluate(
            "() => [document.querySelector('.conv-view > .run-rail:not(.left)'),"
            " document.querySelector('.conv-main')].map((e) => Math.round(e.getBoundingClientRect().width))")

    for vw in (1960, 2400):
        ui_page.set_viewport_size({"width": vw, "height": 900})
        assert _root_var(ui_page, "--runrail-r-w") == "300px"
        rail_w, main_w = widths()
        assert rail_w == 300, (vw, rail_w)
        # the viewport less the nav rail, both side rails, the gaps and the padding
        assert main_w > vw - 900, (vw, main_w)
    ui_page.locator(".sb-grip.runrail-r").click()
    assert _root_var(ui_page, "--runrail-r-w") == "0px"
    _, main_after = widths()
    assert main_after >= main_w + 290, (main_w, main_after)


def test_the_run_view_rail_is_a_resizable_column_at_every_wide_width(ui, ui_page):
    """The run page's right rail keeps the same contract as a conversation's: beside the transcript
    at every width but a phone's, which gives and takes the width. The left one is held in
    tests/ui/run/test_routine_rail.py."""
    ui.seed_run("uir", "20260715-140000", "finished", summary="done")
    ui_page.set_viewport_size({"width": 1280, "height": 900})
    ui_page.goto(f"{ui.url}/#/run/uir:20260715-140000")
    grip = ui_page.locator(".run-view > .sb-grip.runrail-r")
    expect(grip).to_be_visible()
    assert _root_var(ui_page, "--runrail-r-w") == "280px"

    def main_width():
        return ui_page.evaluate(
            "() => Math.round(document.querySelector('.run-main').getBoundingClientRect().width)")

    before = main_width()
    _drag(ui_page, grip, -40)                                  # its border is on its left
    w = int(_root_var(ui_page, "--runrail-r-w").replace("px", ""))
    assert 305 <= w <= 330, w
    assert main_width() < before                               # the transcript gave the width up

    ui_page.locator(".run-view > .sb-grip.runrail-r").click()  # hide → the transcript widens
    assert _root_var(ui_page, "--runrail-r-w") == "0px"
    expect(ui_page.locator(".run-view > .run-rail:not(.left)")).to_be_hidden()
    assert main_width() > before
    ui_page.locator(".run-view > .sb-grip.runrail-r").click()  # and comes back
    expect(ui_page.locator(".run-view > .run-rail:not(.left)")).to_be_visible()

    ui_page.set_viewport_size({"width": 900, "height": 900})   # still a column mid-width
    expect(ui_page.locator(".run-view > .sb-grip.runrail-r")).to_be_visible()
    ui_page.set_viewport_size({"width": 700, "height": 900})   # stacked on a phone, no grip
    expect(ui_page.locator(".run-view > .sb-grip.runrail-r")).to_be_hidden()
    expect(ui_page.locator(".run-view > .run-rail:not(.left)")).to_be_visible()
