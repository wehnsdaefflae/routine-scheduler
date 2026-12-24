"""The new-conversation screen LISTS the playbooks (D307), asserted where the list is built —
in the browser. The screen used to offer them through a `<select>` whose options were bare
titles, so a playbook's `when` and `axis` were visible only AFTER it was picked and somebody who
did not already know playbooks existed had nothing to see; the operator decided (2026-11-21,
code review) that starting from a playbook must be readable where a conversation starts. Three
things are checked here and nowhere else: the card carries the `when` and the axis without a
click, clicking one SELECTS it (the value the composer posts, so the empty first message is
accepted), and an EMPTY library renders no list rather than an empty box.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from playwright.sync_api import expect

from rsched.library.playbooks import playbooks

from .helpers import open_playbooks

CARD = ".pb-card"
LIST = ".pb-pick"


def _main(title: str, when: str, axis: str, tags: list[str], setup: str = "") -> str:
    tag_lines = "".join(f"\n  - {t}" for t in tags)
    return (f"---\ntitle: {title}\nwhen: {when}\naxis: {axis}\ntags:{tag_lines}\n{setup}---\n\n"
            "## Instructions\n1. do the thing\n")


def _library(ui) -> Path:
    """The fixture console's library home — where its playbooks live (the `ui` fixture copies
    the seeded template into `tmp/library` and points `libraries_home` at it)."""
    return ui.tmp / "library"


def _empty(ui) -> Path:
    """A library whose `playbooks/` dir EXISTS and holds none — which is what an instance that
    has deleted its last playbook looks like. Removing the directory itself would be a
    different case: the catalog read then fails, the console's `.catch` renders nothing, and
    the empty-library assertion below would pass without the production branch ever running
    (measured 2026-11-22: that spelling held green through its own neuter)."""
    home = _library(ui)
    pb = home / "playbooks"
    pb.mkdir(parents=True, exist_ok=True)
    for sub in pb.iterdir():
        if sub.is_dir():
            shutil.rmtree(sub)
    return home


def _seed_two(ui) -> Path:
    """Two playbooks of our own in a library holding nothing else, so the order they render in
    is the catalog's (`list_playbooks` sorts by slug) and no seed playbook joins the count."""
    home = _empty(ui)
    playbooks.write_playbook(home, "audit-a-tree", main=_main(
        "Audit a tree", "a codebase needs a once-over before a release",
        "which tree, and how deep", ["code", "review"]))
    playbooks.write_playbook(home, "brief-a-vendor", main=_main(
        "Brief a vendor", "a supplier needs the work written down",
        "which vendor and which job", ["writing"]))
    return home


def _seed_many(ui, n: int) -> Path:
    """A library the size of the live one (11 playbooks on 2026-12-05), each carrying a `when`
    and an axis as long as the seeded ones do — the catalog whose card grid the operator was
    looking at when he asked for the space back."""
    home = _empty(ui)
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
    """SPACE, measured on the operator's own screen (b18, 2026-12-05: "we need another way to
    select the playbook in conversations. it takes up way too much space atm"). With a real
    library the cards are ONE CLICK away instead of always on screen, and the composer's own
    action — message box and start button — is reachable without scrolling a 1440x900 desktop.
    Folded is not hidden: the fold's own line names every playbook, so somebody who does not
    know playbooks exist still sees them, which is what D307 bought and this keeps.
    """
    _seed_many(ui, 11)
    ui_page.set_viewport_size({"width": 1440, "height": 900})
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
    """The fold may never hide WHICH playbook the conversation starts from: picking one writes
    it into the fold's own line, so a collapsed picker still answers "what am I starting from"
    without a click."""
    _seed_two(ui)
    ui_page.goto(f"{ui.url}/#/conversations")
    ui_page.locator(".pb-pick > summary").click()
    ui_page.locator('[data-pb="brief-a-vendor"]').click()
    expect(ui_page.locator(".pb-pick-chosen")).to_have_text("Brief a vendor")
    ui_page.locator(".pb-pick > summary").click()               # fold it again
    expect(ui_page.locator(CARD).first).to_be_hidden()
    expect(ui_page.locator(".pb-pick-chosen")).to_have_text("Brief a vendor")


def test_two_playbooks_render_as_rows_and_the_picked_one_shows_its_axis(ui, ui_page):
    """Both are readable before anything is clicked — title, the one-line `when` and the tags,
    in the library's order — and the "varies:" axis opens on the row that is picked."""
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
    """The click carries the value the composer posts: with a playbook picked the first message
    may be left empty, because the playbook IS the brief — and the selection is undoable from
    the card's own "start fresh instead", which is absent until something is selected."""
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
    """Undo returns the screen to where it started: nothing pressed, no undo control, and the
    message box asking for the task again."""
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
    """The negative half: with no playbooks the list is ABSENT, not an empty box — a count, not
    a visibility check, because an empty wrapper is exactly what the order rules out and it
    would pass every content assertion above vacuously."""
    _empty(ui)
    ui_page.goto(f"{ui.url}/#/conversations")
    expect(ui_page.locator(".conv-new textarea")).to_be_visible()
    # WAIT FOR THE RENDER FIRST. `to_have_count(0)` is satisfied the instant it is asked, so
    # asserting absence straight after the navigation can pass before `/api/playbooks` has
    # answered — proving nothing about the branch. The host stamps the catalog's size whether
    # or not it mounts anything, so this waits for the empty render itself.
    expect(ui_page.locator('[data-pb-count="0"]')).to_have_count(1)
    expect(ui_page.locator(LIST)).to_have_count(0)
    expect(ui_page.locator(CARD)).to_have_count(0)


def _seed_three(ui) -> Path:
    """`_seed_two` plus a second `code` playbook whose setup asks for `shell`, so one tag is
    shared (a chip) and one row carries a permission."""
    home = _seed_two(ui)
    playbooks.write_playbook(home, "change-the-code", main=_main(
        "Change the code", "something in the repo is wrong and should be fixed",
        "which repo and which defect", ["code"],
        setup="setup:\n  permissions: [shell]\n  rules: []\n"))
    return home


def test_the_search_narrows_the_rows_and_enter_picks_the_first(ui, ui_page):
    """Every word must match somewhere in a row (title, `when`, axis or tags); the count says
    how many are left; Enter picks the first row still shown; a search that matches nothing
    says so, and never hides the row already picked."""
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
    """Only a tag two playbooks share becomes a chip, and pressing it narrows to them; a
    playbook whose setup proposes a permission says so on its row before it is picked."""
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
