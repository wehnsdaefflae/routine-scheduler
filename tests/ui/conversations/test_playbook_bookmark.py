"""A playbook is MARKED from the picker, and the marked ones come first — so the one a person
reaches for weekly is at the top instead of being found by reading all of them. F1115, in Mark's
own words: "I wanna be able to bookmark particular conversation templates / presets"."""

from __future__ import annotations

from pathlib import Path

from playwright.sync_api import expect

from conversation_page import empty_playbooks
from rsched.core.frontmatter import parse_lenient
from rsched.library import playbooks
from ui_helpers import open_playbooks, until
from ui_shots import shoot
from viewports import WIDE

CARD = ".pb-card"
MARK = ".pb-mark"


def _main(title: str) -> str:
    return (f"---\ntitle: {title}\nwhen: it fits this job\naxis: what varies\n"
            "tags:\n  - one\n---\n\n## Instructions\n1. do the thing\n")


def _seed_three(ui) -> Path:
    """Three playbooks whose slugs sort a-b-c, so a changed order is unambiguous."""
    home = empty_playbooks(ui)
    for slug, title in (("aaa-one", "Aaa one"), ("bbb-two", "Bbb two"), ("ccc-three", "Ccc three")):
        playbooks.write_playbook(home, slug, main=_main(title))
    return home


def _marked(home: Path, slug: str) -> bool:
    meta, _ = parse_lenient((playbooks.playbooks_dir(home) / slug / "MAIN.md")
                            .read_text(encoding="utf-8"))
    return bool(meta.get(playbooks.BOOKMARK))


def test_marking_a_playbook_puts_it_first_and_outlives_the_browser(ui, ui_page):
    """One click marks it; the list redraws with it on top, and a reload — a different browser,
    as far as the store is concerned — shows the same order, because the mark is in the
    playbook's own MAIN.md and not in this browser."""
    home = _seed_three(ui)
    ui_page.set_viewport_size(WIDE)
    ui_page.goto(f"{ui.url}/#/conversations")
    open_playbooks(ui_page)
    expect(ui_page.locator(CARD).first).to_have_attribute("data-pb", "aaa-one")

    ui_page.locator('[data-pb-mark="ccc-three"]').click()
    expect(ui_page.locator(CARD).first).to_have_attribute("data-pb", "ccc-three")
    expect(ui_page.locator('[data-pb-mark="ccc-three"]')).to_have_attribute("aria-pressed", "true")
    until(lambda: _marked(home, "ccc-three"), what="the mark on disk", page=ui_page)
    shoot(ui_page, "playbook-marked")

    ui_page.reload()
    open_playbooks(ui_page)
    expect(ui_page.locator(CARD).first).to_have_attribute("data-pb", "ccc-three")
    expect(ui_page.locator('[data-pb-mark="ccc-three"]')).to_have_attribute("aria-pressed", "true")


def test_marking_does_not_pick_the_playbook(ui, ui_page):
    """The mark and the row are two acts: a click on the star must not seed the conversation from
    that playbook, or marking one would silently rewrite the brief."""
    _seed_three(ui)
    ui_page.set_viewport_size(WIDE)
    ui_page.goto(f"{ui.url}/#/conversations")
    open_playbooks(ui_page)
    ui_page.locator('[data-pb-mark="bbb-two"]').click()
    expect(ui_page.locator('[data-pb-mark="bbb-two"]')).to_have_attribute("aria-pressed", "true")
    # nothing is picked: no row reads as on, and the undo is not offered
    expect(ui_page.locator(f"{CARD}.pb-on")).to_have_count(0)
    expect(ui_page.locator(".pb-fresh")).to_have_count(0)


def test_unmarking_puts_it_back_in_the_plain_order(ui, ui_page):
    """A mark is undone with the same control, and the library returns to its slug order."""
    home = _seed_three(ui)
    ui_page.set_viewport_size(WIDE)
    ui_page.goto(f"{ui.url}/#/conversations")
    open_playbooks(ui_page)
    ui_page.locator('[data-pb-mark="ccc-three"]').click()
    expect(ui_page.locator(CARD).first).to_have_attribute("data-pb", "ccc-three")
    ui_page.locator('[data-pb-mark="ccc-three"]').click()
    expect(ui_page.locator(CARD).first).to_have_attribute("data-pb", "aaa-one")
    until(lambda: not _marked(home, "ccc-three"), what="the mark cleared on disk", page=ui_page)


def test_the_closed_fold_names_the_marked_ones(ui, ui_page):
    """Folded is the default, and its one line is all a person sees: it has to say which are
    marked, or the mark is invisible until the fold is opened."""
    _seed_three(ui)
    ui_page.set_viewport_size(WIDE)
    ui_page.goto(f"{ui.url}/#/conversations")
    open_playbooks(ui_page)
    ui_page.locator('[data-pb-mark="bbb-two"]').click()
    expect(ui_page.locator('[data-pb-mark="bbb-two"]')).to_have_attribute("aria-pressed", "true")
    names = ui_page.locator(".pb-pick-names")
    expect(names).to_contain_text("★ Bbb two")
    assert "★ Aaa one" not in names.inner_text()


def test_picking_a_marked_playbook_still_works(ui, ui_page):
    """The row is unchanged by the star beside it: it still picks, and still offers the undo."""
    _seed_three(ui)
    ui_page.set_viewport_size(WIDE)
    ui_page.goto(f"{ui.url}/#/conversations")
    open_playbooks(ui_page)
    ui_page.locator('[data-pb-mark="bbb-two"]').click()
    expect(ui_page.locator(CARD).first).to_have_attribute("data-pb", "bbb-two")
    ui_page.locator('[data-pb="bbb-two"]').click()
    expect(ui_page.locator('[data-pb="bbb-two"]')).to_have_attribute("aria-pressed", "true")
    expect(ui_page.locator(".pb-fresh")).to_be_visible()
