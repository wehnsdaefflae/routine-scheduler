"""A run's proposed revision of its OWN recipe, as a card: applying it resumes that run with the
recipe writable, so the card offers the click exactly when the server would take it."""

from __future__ import annotations

from playwright.sync_api import expect

from rsched.core.paths import atomic_write_json, read_json
from ui_helpers import until

LINE = "stages/scan.md — read state/cursor.json before the feed; two turns went on re-deriving it"
RUN = "20261025-140000"


def _card(ui, page, *, lines=(LINE,), run: str | None = "finished"):
    """The card of a revision that a run of `uir` proposed; `run` is that run's state now, None for
    one no longer on disk."""
    pid = "pc-20261025-140000-bbbbbb"
    atomic_write_json(ui.routines / ".control" / "pending-creations" / f"{pid}.json", {
        "id": pid, "kind": "recipe-revision", "routine": "uir", "run_id": f"uir:{RUN}",
        "created_at": "2026-10-25T14:00:00+02:00",
        "summary": f"uir proposes a revision to its own recipe — {lines[0]}",
        "fields": {"lines": list(lines), "run_id": f"uir:{RUN}"}})
    if run:
        ui.seed_run("uir", RUN, run)
    page.goto(f"{ui.url}/#/questions")
    card = page.locator("[data-recipe]")
    expect(card).to_have_count(1)
    return card


def _unlock(ui):
    """The file that lets the resumed run write its recipe, and tells it what to change."""
    return ui.routine_dir("uir") / "runs" / RUN / "revise.json"


def test_the_band_shows_the_revisions_in_the_runs_own_words(ui, ui_page):
    """The lines are what is approved, so they are on the card, with the two ways to apply them and
    never the generic "create it"."""
    card = _card(ui, ui_page)
    expect(ui_page.locator(".q-group-head", has_text="recipe revisions")).to_be_visible()
    expect(card).to_contain_text("proposes 1 revision to its own recipe")
    # the lines ARE what is being approved, so they are on the card, not folded away
    expect(card.locator("[data-recipe-line]")).to_contain_text("read state/cursor.json")
    expect(card).to_contain_text("resumes that run with its recipe writable")
    # its run is over, so both ways of applying it are open and nothing says why not
    expect(card.get_by_role("button", name="apply it")).to_be_enabled()
    expect(card.get_by_role("button", name="edit", exact=True)).to_be_enabled()
    expect(card.locator("[data-recipe-blocked]")).to_have_count(0)
    # a kind the band does not know is offered as a creation, whose click can only be refused
    expect(ui_page.get_by_role("button", name="create it")).to_have_count(0)
    expect(ui_page.locator(".q-group-head", has_text="queued creations")).to_have_count(0)


def test_applying_it_unlocks_the_proposing_run_and_leaves_the_card_standing(ui, ui_page):
    """The click only ARMS the run. The card stays until the edit is really made, or a run that died
    before it would take the approval with it."""
    _card(ui, ui_page)
    ui_page.get_by_role("button", name="apply it").click()
    expect(ui_page.locator("#toast")).to_contain_text("recipe writable")
    expect(ui_page.locator(".q-group-head", has_text="recipe revisions")).to_be_visible()
    assert "read state/cursor.json" in read_json(_unlock(ui))["instruction"]


def test_discard_confirms_then_clears_the_row(ui, ui_page):
    """A discard asks why before it can be confirmed, because the proposer is told the reason."""
    _card(ui, ui_page)
    ui_page.get_by_role("button", name="discard").click()
    gate = ui_page.locator(".modal-overlay")
    confirm = gate.get_by_role("button", name="discard")
    expect(confirm).to_be_disabled()                    # nothing said yet about WHY
    gate.locator("select").select_option("not wanted")      # the dialog's only select
    confirm.click()
    expect(ui_page.locator("#toast")).to_contain_text("the proposing routine was told")
    expect(ui_page.locator("[data-recipe]")).to_have_count(0)


def test_edit_and_apply_hands_the_leg_the_operators_own_wording(ui, ui_page):
    """A proposal is prose, so editing it is rewording what the resumed run is told: the operator's
    version reaches it, marked as his."""
    card = _card(ui, ui_page)
    card.get_by_role("button", name="edit", exact=True).click()
    box = card.locator("textarea.code")
    expect(box).to_have_value(LINE)                     # prefilled with what the run proposed
    box.fill("stages/scan.md — read state/cursor.json FIRST, before the feed")
    card.get_by_role("button", name="apply edited", exact=True).click()
    expect(ui_page.locator("#toast")).to_contain_text("your wording")
    instruction = read_json(_unlock(ui))["instruction"]
    assert "read state/cursor.json FIRST, before the feed" in instruction
    assert "THE LINES BELOW ARE HIS" in instruction     # not passed off as the run's own
    assert "two turns went on re-deriving it" not in instruction
    # it stands until the edit is made, so his wording survives a run that dies before that
    expect(ui_page.locator("[data-recipe]")).to_have_count(1)


def test_cancelling_an_edit_restores_the_lines_and_applies_nothing(ui, ui_page):
    """The editor is a draft: while it is open the unedited lines cannot be applied, and cancelling
    leaves the proposal as the run filed it."""
    card = _card(ui, ui_page)
    card.get_by_role("button", name="edit", exact=True).click()
    card.locator("textarea.code").fill("main.md — something else entirely")
    # it would apply the RUN's lines, with his own on screen
    expect(card.get_by_role("button", name="apply it")).to_be_disabled()
    card.get_by_role("button", name="cancel", exact=True).click()
    expect(card.get_by_role("button", name="apply it")).to_be_enabled()
    expect(card.locator("textarea.code")).to_have_count(0)
    expect(card.locator("[data-recipe-line]")).to_contain_text("read state/cursor.json")
    assert not _unlock(ui).exists()


def test_discard_can_tell_the_routine_the_change_was_already_made_by_hand(ui, ui_page):
    """Told only that its revision was not wanted, the next run would reason from a lie about its
    own recipe."""
    _card(ui, ui_page)
    ui_page.get_by_role("button", name="discard").click()
    gate = ui_page.locator(".modal-overlay")
    gate.locator("select").select_option("already done")
    gate.get_by_role("button", name="discard").click()
    expect(ui_page.locator("[data-recipe]")).to_have_count(0)
    inbox = ui.routines / "uir" / "inbox"
    until(lambda: list(inbox.glob("msg-pending-*.json")), what="the routine was told")
    text = read_json(next(inbox.glob("msg-pending-*.json")))["text"]
    assert "already made this change himself" in text
    assert "was not wanted" not in text


def test_a_live_proposing_run_is_not_offered_the_click_the_server_refuses(ui, ui_page):
    """Both ways to apply it are refused while its run is live, so the card says when it unlocks
    instead of spending a click to find out; discarding stays open."""
    card = _card(ui, ui_page, run="running")
    note = card.locator("[data-recipe-blocked]")
    expect(note).to_have_count(1)
    expect(note).to_contain_text("unlocks when the run finishes")
    expect(note).to_contain_text("recipe editing unlocks on a FINISHED run")
    # both controls end in POST …/revise, so both are withheld; discarding is still his
    expect(card.get_by_role("button", name="apply it")).to_be_disabled()
    expect(card.get_by_role("button", name="edit", exact=True)).to_be_disabled()
    expect(card.get_by_role("button", name="discard")).to_be_enabled()


def test_a_pruned_run_says_it_cannot_be_applied_here_rather_than_to_wait(ui, ui_page):
    """The run is gone from disk and nothing is coming, so the card must not say to wait: it carries
    the route's own sentence."""
    card = _card(ui, ui_page, run=None)
    note = card.locator("[data-recipe-blocked]")
    expect(note).to_have_count(1)
    expect(note).to_contain_text("cannot be applied from here")
    expect(note).to_contain_text("no longer on disk")
    expect(note).not_to_contain_text("unlocks when the run finishes")
    expect(card.get_by_role("button", name="apply it")).to_be_disabled()


def test_a_run_still_winding_down_withholds_the_click_too(ui, ui_page):
    """The status says finished before the process has exited, and the route refuses for the whole
    of that tail."""
    ui.runner.active["routines", "uir"] = object()        # the process has not exited yet
    card = _card(ui, ui_page)
    note = card.locator("[data-recipe-blocked]")
    expect(note).to_have_count(1)
    expect(note).to_contain_text("still winding down")
    expect(card.get_by_role("button", name="apply it")).to_be_disabled()
    expect(card.get_by_role("button", name="discard")).to_be_enabled()


def test_several_revisions_are_all_listed(ui, ui_page):
    """Each proposed line stands on the card, and the headline counts them."""
    card = _card(ui, ui_page, lines=(LINE, "main.md — drop the duplicate recheck step"))
    expect(card).to_contain_text("proposes 2 revisions to its own recipe")
    expect(card.locator("[data-recipe-line]")).to_have_count(2)
