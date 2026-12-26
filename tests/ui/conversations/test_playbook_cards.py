"""The new-conversation screen lists the playbooks where a conversation starts: folded under a line
that names them all, each row saying when it is for, and picking one makes it the brief."""

from __future__ import annotations

from pathlib import Path

from playwright.sync_api import expect

from conversation_page import empty_playbooks
from rsched.library import playbooks
from ui_helpers import open_playbooks
from viewports import WIDE

CARD = ".pb-card"
LIST = ".pb-pick"


def _main(title: str, when: str, axis: str, tags: list[str], setup: str = "") -> str:
    tag_lines = "".join(f"\n  - {t}" for t in tags)
    return (f"---\ntitle: {title}\nwhen: {when}\naxis: {axis}\ntags:{tag_lines}\n{setup}---\n\n"
            "## Instructions\n1. do the thing\n")


def _seed_two(ui) -> Path:
    """Two playbooks in a library that holds no other; the list is in the order of their slugs."""
    home = empty_playbooks(ui)
    playbooks.write_playbook(home, "audit-a-tree", main=_main(
        "Audit a tree", "a codebase needs a once-over before a release",
        "which tree, and how deep", ["code", "review"]))
    playbooks.write_playbook(home, "brief-a-vendor", main=_main(
        "Brief a vendor", "a supplier needs the work written down",
        "which vendor and which job", ["writing"]))
    return home


def _seed_many(ui, n: int) -> Path:
    """`n` playbooks whose texts are as long as real ones."""
    home = empty_playbooks(ui)
    when = ("somebody needs this done on a recurring basis and the shape of the work is known "
            "well enough to write down once and reuse every time it comes up again")
    axis = ("which source the work reads, which artefact it leaves behind, who reads that "
            "artefact afterwards, how often the whole thing should fire, and whatever the "
            "source needs by way of credentials before any of it can run")
    for i in range(1, n + 1):
        playbooks.write_playbook(home, f"playbook-{i:02d}", main=_main(
            f"Playbook {i}", when, axis, ["one", "two", "three"]))
    return home


def test_the_list_is_folded_by_default_and_still_names_every_playbook(ui, ui_page):
    """Folded, a large library leaves the message box and the start button on the first screen, and
    its line still tells somebody who does not know playbooks that there are some. Opened, the rows
    scroll in a box of their own."""
    _seed_many(ui, 11)
    ui_page.set_viewport_size(WIDE)
    ui_page.goto(f"{ui.url}/#/conversations")
    expect(ui_page.locator('[data-pb-count="11"]')).to_have_count(1)
    # folded: not one card is on screen, while the titles are
    expect(ui_page.locator(CARD).first).to_be_hidden()
    expect(ui_page.locator(".pb-pick-names")).to_contain_text("Playbook 1")
    expect(ui_page.locator(".pb-pick-names")).to_contain_text("Playbook 11")

    # the primary action is above the fold, which is the whole point of folding
    box = ui_page.locator(".conv-new textarea").bounding_box()
    send = ui_page.get_by_role("button", name="start conversation").bounding_box()
    assert box["y"] + box["height"] < 900, box
    assert send["y"] + send["height"] < 900, send

    # one click opens the rows, and the search box takes the keyboard
    ui_page.locator(".pb-pick > summary").click()
    expect(ui_page.locator(CARD)).to_have_count(11)
    expect(ui_page.locator(".pb-find")).to_be_focused()
    expect(ui_page.locator(".pb-pick-count")).to_have_text("11 playbooks")
    first = ui_page.locator(CARD).first
    expect(first.locator(".pb-card-when")).to_be_visible()
    # however long the library, the rows scroll inside a bounded box rather than the page
    list_box = ui_page.locator(".pb-pick-list").bounding_box()
    assert list_box["height"] <= 26 * 16 + 1, list_box


def test_a_picked_playbook_is_named_in_the_fold_it_is_hidden_behind(ui, ui_page):
    """The fold may never hide WHICH playbook the conversation starts from."""
    _seed_two(ui)
    ui_page.goto(f"{ui.url}/#/conversations")
    ui_page.locator(".pb-pick > summary").click()
    ui_page.locator('[data-pb="brief-a-vendor"]').click()
    expect(ui_page.locator(".pb-pick-chosen")).to_have_text("Brief a vendor")
    ui_page.locator(".pb-pick > summary").click()               # fold it again
    expect(ui_page.locator(CARD).first).to_be_hidden()
    expect(ui_page.locator(".pb-pick-chosen")).to_have_text("Brief a vendor")


def test_two_playbooks_render_as_rows_and_the_picked_one_shows_its_axis(ui, ui_page):
    """Title, purpose and tags are readable before anything is clicked; what varies opens on the
    picked row."""
    _seed_two(ui)
    ui_page.goto(f"{ui.url}/#/conversations")
    open_playbooks(ui_page)
    cards = ui_page.locator(CARD)
    expect(cards).to_have_count(2)
    # the `<select>` is gone from the composer panel (the pre-start settings keep their own)
    expect(ui_page.locator(".conv-new select")).to_have_count(0)
    first, second = cards.nth(0), cards.nth(1)
    expect(first.locator(".pb-card-title")).to_have_text("Audit a tree")
    expect(first.locator(".pb-card-when")).to_have_text(
        "a codebase needs a once-over before a release")
    expect(first.locator(".pb-tag")).to_have_count(2)
    expect(second.locator(".pb-card-title")).to_have_text("Brief a vendor")
    expect(first.locator(".pb-card-axis")).to_be_hidden()
    first.click()
    expect(first.locator(".pb-card-axis")).to_be_visible()
    expect(first.locator(".pb-card-axis")).to_have_text("varies: which tree, and how deep")
    expect(second.locator(".pb-card-axis")).to_be_hidden()


def test_clicking_a_card_selects_it_and_an_empty_first_message_is_accepted(ui, ui_page):
    """The playbook IS the brief, so nothing more has to be typed; one is selected at a time and the
    choice is recorded with the conversation."""
    _seed_two(ui)
    ui_page.goto(f"{ui.url}/#/conversations")
    open_playbooks(ui_page)
    card = ui_page.locator('[data-pb="brief-a-vendor"]')
    expect(card).to_have_attribute("aria-pressed", "false")
    expect(ui_page.locator(".pb-fresh")).to_have_count(0)

    card.click()
    expect(card).to_have_attribute("aria-pressed", "true")
    expect(card).to_have_class("pb-card pb-on")
    expect(ui_page.locator('[data-pb="audit-a-tree"]')).to_have_attribute(
        "aria-pressed", "false")                              # one selection, not two
    expect(ui_page.locator(".pb-fresh")).to_have_count(1)
    expect(ui_page.locator(".conv-new textarea")).to_have_attribute(
        "placeholder", "Optional — anything specific for this run? The playbook is the brief…")

    ui_page.get_by_role("button", name="start conversation").click()
    ui_page.wait_for_url("**/conversations/**")
    slug = ui_page.url.rsplit("/", 1)[-1]
    config = (ui.conversations / slug / "routine.yaml").read_text(encoding="utf-8")
    assert "brief-a-vendor" in config, config


def test_start_fresh_instead_undoes_the_selection(ui, ui_page):
    """Undone, the screen asks for the task again."""
    _seed_two(ui)
    ui_page.goto(f"{ui.url}/#/conversations")
    open_playbooks(ui_page)
    card = ui_page.locator('[data-pb="audit-a-tree"]')
    card.click()
    expect(card).to_have_attribute("aria-pressed", "true")

    ui_page.locator(".pb-fresh").click()
    expect(card).to_have_attribute("aria-pressed", "false")
    expect(ui_page.locator(".pb-fresh")).to_have_count(0)
    expect(ui_page.locator(".conv-new textarea")).to_have_attribute(
        "placeholder",
        "What should the agent do? The first message becomes the conversation's task…")


def test_an_empty_library_renders_no_list_at_all(ui, ui_page):
    """Absent, not an empty box."""
    empty_playbooks(ui)
    ui_page.goto(f"{ui.url}/#/conversations")
    expect(ui_page.locator(".conv-new textarea")).to_be_visible()
    # stamped by the empty render itself: an absence asked before it proves nothing
    expect(ui_page.locator('[data-pb-count="0"]')).to_have_count(1)
    expect(ui_page.locator(LIST)).to_have_count(0)
    expect(ui_page.locator(CARD)).to_have_count(0)


def _seed_three(ui) -> Path:
    """`_seed_two` plus one that shares a tag and whose setup asks for `shell`."""
    home = _seed_two(ui)
    playbooks.write_playbook(home, "change-the-code", main=_main(
        "Change the code", "something in the repo is wrong and should be fixed",
        "which repo and which defect", ["code"],
        setup="setup:\n  permissions: [shell]\n  rules: []\n"))
    return home


def test_the_search_narrows_the_rows_and_enter_picks_the_first(ui, ui_page):
    """Every word must match somewhere in a row, Enter takes the first one left, and a row already
    picked is never hidden by a search."""
    _seed_two(ui)
    ui_page.goto(f"{ui.url}/#/conversations")
    open_playbooks(ui_page)
    find = ui_page.locator(".pb-find")
    find.fill("vendor job")
    expect(ui_page.locator('[data-pb="audit-a-tree"]')).to_be_hidden()
    expect(ui_page.locator('[data-pb="brief-a-vendor"]')).to_be_visible()
    expect(ui_page.locator(".pb-pick-count")).to_have_text("1 of 2 playbooks")
    find.press("Enter")
    expect(ui_page.locator('[data-pb="brief-a-vendor"]')).to_have_attribute("aria-pressed", "true")
    expect(ui_page.locator(".pb-pick-chosen")).to_have_text("Brief a vendor")

    find.fill("nothing like this")
    expect(ui_page.locator('[data-pb="brief-a-vendor"]')).to_be_visible()   # the pick stays
    ui_page.locator(".pb-fresh").click()
    expect(ui_page.locator(".pb-none")).to_be_visible()
    expect(ui_page.locator(".pb-pick-count")).to_have_text("0 of 2 playbooks")
    find.press("Escape")
    expect(ui_page.locator(CARD)).to_have_count(2)
    expect(ui_page.locator(".pb-none")).to_be_hidden()
    expect(ui_page.locator(".pb-pick-count")).to_have_text("2 playbooks")


def test_a_shared_tag_is_a_chip_and_a_setup_permission_is_named_on_the_row(ui, ui_page):
    """A tag only one playbook has would filter to one row, so it is no chip; a permission the setup
    asks for is said before the row is picked."""
    _seed_three(ui)
    ui_page.goto(f"{ui.url}/#/conversations")
    open_playbooks(ui_page)
    expect(ui_page.locator(".pb-chip")).to_have_count(1)
    chip = ui_page.locator('[data-pb-tag="code"]')
    expect(chip).to_contain_text("2")
    chip.click()
    expect(chip).to_have_attribute("aria-pressed", "true")
    expect(ui_page.locator('[data-pb="brief-a-vendor"]')).to_be_hidden()
    expect(ui_page.locator(".pb-pick-count")).to_have_text("2 of 3 playbooks")
    chip.click()
    expect(ui_page.locator('[data-pb="brief-a-vendor"]')).to_be_visible()

    needs = ui_page.locator('[data-pb="change-the-code"] .pb-card-needs')
    expect(needs).to_have_text("needs shell")
    expect(ui_page.locator('[data-pb="audit-a-tree"] .pb-card-needs')).to_have_count(0)
