"""The navigation sets the development pages apart from the production ones, on every width and
theme."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from viewports import NAV, PHONE, WIDE

DEV = ("changes", "stats", "library")


def _group_of(page, nav: str) -> str:
    return page.evaluate(
        """(nav) => { const a = document.querySelector(`.topbar a[data-nav="${nav}"]`);
                     return a.closest('.nav-zone.dev') ? 'dev' : 'prod'; }""", nav)


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_the_rail_sets_development_apart_in_both_themes(ui, ui_page, theme):
    """Changes, Stats and Library ride one group named Develop for screen readers and set apart
    on screen by ONE hairline rule above it — no tint, no word — on either theme's rail."""
    ui_page.add_init_script(f"localStorage.setItem('rsched_theme', {theme!r})")
    ui_page.set_viewport_size(WIDE)
    ui_page.goto(f"{ui.url}/#/changes")
    zone = ui_page.locator(".nav-zone.dev")
    expect(zone.locator(".nav-group")).to_have_text("Develop")
    expect(zone.locator("a[data-nav]")).to_have_count(3)
    assert [_group_of(ui_page, n) for n in DEV] == ["dev"] * 3
    for nav in ("conversations", "questions", "messages", "dashboard", "settings", "help"):
        assert _group_of(ui_page, nav) == "prod", f"{nav} rides the Develop group"

    marks = ui_page.evaluate("""() => {
      const z = getComputedStyle(document.querySelector('.nav-zone.dev'));
      const label = document.querySelector('.nav-zone.dev .nav-group').getBoundingClientRect();
      return { rule: z.borderTopWidth, style: z.borderTopStyle, bg: z.backgroundColor,
               labelArea: label.width * label.height,
               nav: document.querySelector('.nav-zone.dev a.active')?.dataset.nav };
    }""")
    assert marks["rule"] == "1px" and marks["style"] == "solid", marks
    assert marks["bg"] == "rgba(0, 0, 0, 0)", marks           # no tint
    assert marks["labelArea"] <= 1, marks                     # no word on screen
    assert marks["nav"] == "changes"


def test_the_band_survives_the_icon_rail_and_the_bottom_bar(ui, ui_page):
    """Below 1180px the labels go and below 860px the rail is one row of icons: the Develop
    group stays a ruled-off run of them — never a row of its own — and the bar still fits."""
    ui_page.set_viewport_size({"width": 1000, "height": 900})
    ui_page.goto(f"{ui.url}/#/stats")
    zone = ui_page.locator(".nav-zone.dev")
    expect(zone).to_be_visible()
    expect(zone.locator(".nav-group")).to_be_hidden()
    assert ui_page.evaluate(
        "() => getComputedStyle(document.querySelector('.nav-zone.dev')).borderTopWidth") == "1px"

    ui_page.set_viewport_size(PHONE)
    ui_page.goto(f"{ui.url}/#/stats")
    expect(ui_page.locator(NAV).first).to_be_visible()
    rows = ui_page.evaluate(f"""() => [...document.querySelectorAll({NAV!r})]
        .map((a) => Math.round(a.getBoundingClientRect().top))""")
    assert len(set(rows)) == 1, f"the bottom bar broke into rows: {rows}"
    box = zone.bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= PHONE["width"] + 1
    assert ui_page.evaluate(   # the rule turns to stand beside the group in one row
        "() => getComputedStyle(document.querySelector('.nav-zone.dev')).borderLeftWidth") == "1px"
    active = ui_page.locator(".nav-zone.dev a.active")
    expect(active).to_have_attribute("data-nav", "stats")
