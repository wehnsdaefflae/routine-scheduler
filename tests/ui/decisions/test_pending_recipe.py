"""D200's card on the REAL Decisions page: a run's proposed revision to its OWN recipe."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from rsched.core.paths import atomic_write_json, read_json
from ui_helpers import until

LINE = "stages/scan.md — read state/cursor.json before the feed; two turns went on re-deriving it"


def _queue(ui, *, pid="pc-20261025-140000-bbbbbb", routine="uir", ts="20261025-140000",
           lines=(LINE,)):
    d = ui.routines / ".control" / "pending-creations"
    d.mkdir(parents=True, exist_ok=True)
    atomic_write_json(d / f"{pid}.json", {
        "id": pid, "kind": "recipe-revision", "routine": routine,
        "run_id": f"{routine}:{ts}", "created_at": "2026-10-25T14:00:00+02:00",
        "summary": f"{routine} proposes a revision to its own recipe — {lines[0]}",
        "fields": {"lines": list(lines), "run_id": f"{routine}:{ts}"}})
    return pid


def test_the_band_shows_the_revisions_in_the_runs_own_words(ui, ui_page):
    _queue(ui)
    ui.seed_run("uir", "20261025-140000", "finished")
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".q-group-head", has_text="recipe revisions")).to_be_visible()
    card = ui_page.locator("[data-recipe]")
    expect(card).to_contain_text("proposes 1 revision to its own recipe")
    # the lines ARE what is being approved, so they are on the card, not folded away
    expect(card.locator("[data-recipe-line]")).to_contain_text("read state/cursor.json")
    expect(card).to_contain_text("resumes that run with its recipe writable")


def test_apply_it_resumes_the_proposing_run_and_the_card_stands_until_the_edit_is_made(ui,
                                                                                      ui_page):
    """F952 reverses what arming does to the card. It used to be consumed at the click, so a leg
    that died before its first action — an exhausted model chain — destroyed the approval with no
    durable record. The click now ARMS the leg and the card STAYS until a finish the model itself
    authored, which is the only evidence the edit was actually made.
    """
    _queue(ui)
    ui.seed_run("uir", "20261025-140000", "finished")
    ui_page.goto(f"{ui.url}/#/questions")
    ui_page.get_by_role("button", name="apply it").click()
    expect(ui_page.locator("#toast")).to_contain_text("recipe writable")
    expect(ui_page.locator(".q-group-head", has_text="recipe revisions")).to_be_visible()
    # the unlock the resumed leg reads at init (runs/revise.py), carrying the run's own words
    from rsched.core.paths import read_json
    marker = read_json(ui.routines / "uir" / "runs" / "20261025-140000" / "revise.json")
    assert "read state/cursor.json" in marker["instruction"]


def test_it_never_offers_the_generic_create_it_button(ui, ui_page):
    """The failure this band exists to prevent: an unmatched kind reads as "lane: ?" and gets a
    materialize button that can only 400."""
    _queue(ui)
    ui.seed_run("uir", "20261025-140000", "finished")
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator("[data-recipe]")).to_be_visible()
    expect(ui_page.get_by_role("button", name="create it")).to_have_count(0)
    expect(ui_page.locator(".q-group-head", has_text="queued creations")).to_have_count(0)


def test_discard_confirms_then_clears_the_row(ui, ui_page):
    _queue(ui)
    ui.seed_run("uir", "20261025-140000", "finished")
    ui_page.goto(f"{ui.url}/#/questions")
    ui_page.get_by_role("button", name="discard").click()
    gate = ui_page.locator(".modal-overlay")
    confirm = gate.get_by_role("button", name="discard")
    expect(confirm).to_be_disabled()                    # nothing said yet about WHY
    gate.locator("select").select_option("not wanted")      # the dialog's only select
    confirm.click()
    expect(ui_page.locator("#toast")).to_contain_text("the proposing routine was told")
    expect(ui_page.locator("[data-recipe]")).to_have_count(0)


def test_edit_and_apply_hands_the_leg_the_operators_own_wording(ui, ui_page):
    """F790, the operator's request: an EDIT option for the proposed revision. The proposal is
    prose, so editing it is rewording what the resumed leg is told to do — his version has to
    reach the unlock marker, and reach it marked as HIS.
    """
    _queue(ui)
    ui.seed_run("uir", "20261025-140000", "finished")
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator("[data-recipe]")
    card.get_by_role("button", name="edit", exact=True).click()
    box = card.locator("textarea.code")
    expect(box).to_have_value(LINE)                     # prefilled with what the run proposed
    box.fill("stages/scan.md — read state/cursor.json FIRST, before the feed")
    card.get_by_role("button", name="apply edited", exact=True).click()
    expect(ui_page.locator("#toast")).to_contain_text("your wording")
    instruction = read_json(
        ui.routines / "uir" / "runs" / "20261025-140000" / "revise.json")["instruction"]
    assert "read state/cursor.json FIRST, before the feed" in instruction
    assert "THE LINES BELOW ARE HIS" in instruction     # not passed off as the run's own
    assert "two turns went on re-deriving it" not in instruction
    # F952: arming no longer consumes the card — it stands until an authored finish proves the
    # edit was made, so HIS wording survives a leg that dies before taking any action.
    expect(ui_page.locator("[data-recipe]")).to_have_count(1)


def test_cancelling_an_edit_restores_the_lines_and_applies_nothing(ui, ui_page):
    """The editor is a draft until he applies it: cancelling must leave the proposal exactly as
    the run filed it, with the card still his to decide.
    """
    _queue(ui)
    ui.seed_run("uir", "20261025-140000", "finished")
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator("[data-recipe]")
    card.get_by_role("button", name="edit", exact=True).click()
    card.locator("textarea.code").fill("main.md — something else entirely")
    # `apply it` would apply the RUN's lines — with his edit on screen, that click is a trap:
    # the one thing he would read it as doing is the one thing it does not do
    expect(card.get_by_role("button", name="apply it")).to_be_disabled()
    card.get_by_role("button", name="cancel", exact=True).click()
    expect(card.get_by_role("button", name="apply it")).to_be_enabled()
    expect(card.locator("textarea.code")).to_have_count(0)
    expect(card.locator("[data-recipe-line]")).to_contain_text("read state/cursor.json")
    assert not (ui.routines / "uir" / "runs" / "20261025-140000" / "revise.json").exists()


def test_discard_can_tell_the_routine_the_change_was_already_made_by_hand(ui, ui_page):
    """The card used to tell the proposing routine one thing only — that its revision "was not
    wanted" — which is false when the operator implemented it himself. Its next run then
    reasons from a lie about its own recipe, so the disposal he picks is what it is told.
    """
    _queue(ui)
    ui.seed_run("uir", "20261025-140000", "finished")
    ui_page.goto(f"{ui.url}/#/questions")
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
    """F885. `apply it` was an enabled button the route answers 409 to while the proposing run
    is live: the operator clicked it at 09:22:33, read "…is running again — recipe editing
    unlocks on a FINISHED run", waited 93 s, clicked again and read the identical refusal. Those
    two toasts were the ONLY two error events in 2 998 trace rows across two days, on a control
    he had clicked 13 times in the window. The row now carries the refusal the POST would raise,
    so the card says when it unlocks instead of spending a click to find out.
    """
    _queue(ui)
    ui.seed_run("uir", "20261025-140000", "running")
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator("[data-recipe]")
    expect(card).to_have_count(1)
    note = card.locator("[data-recipe-blocked]")
    expect(note).to_have_count(1)
    expect(note).to_contain_text("unlocks when the run finishes")
    expect(note).to_contain_text("recipe editing unlocks on a FINISHED run")
    # both controls end in POST …/revise, so both are withheld; discarding is still his
    expect(card.get_by_role("button", name="apply it")).to_be_disabled()
    expect(card.get_by_role("button", name="edit", exact=True)).to_be_disabled()
    expect(card.get_by_role("button", name="discard")).to_be_enabled()


def test_a_pruned_run_says_it_cannot_be_applied_here_rather_than_to_wait(ui, ui_page):
    """The route's OTHER 409: retention pruned the proposing run, so there is no leg to resume.
    "unlocks when the run finishes" would be a lie about that card — nothing is coming — so the
    line says it cannot be applied from here and carries the route's own sentence, which names
    the routine's recipe editor as the way to make the change.
    """
    _queue(ui)                                   # …and no run dir for it on disk
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator("[data-recipe]")
    expect(card).to_have_count(1)
    note = card.locator("[data-recipe-blocked]")
    expect(note).to_have_count(1)
    expect(note).to_contain_text("cannot be applied from here")
    expect(note).to_contain_text("no longer on disk")
    expect(note).not_to_contain_text("unlocks when the run finishes")
    expect(card.get_by_role("button", name="apply it")).to_be_disabled()


def test_a_run_still_winding_down_withholds_the_click_too(ui, ui_page):
    """The window F885 could not see: the engine writes a terminal status BEFORE its process
    winds down, and the daemon drops the run from its active map only once that process exits.
    For the whole of that tail the card was enabled and the route answered 409 with a sentence
    naming the very run as the one in the way — the operator clicked `apply it` on folder-reorg
    at 18:23:43 and again at 18:24:26 and read it twice. The predicate reads the live map
    beside the status file, so the click is withheld with the reason instead.
    """
    _queue(ui)
    ui.seed_run("uir", "20261025-140000", "finished")
    ui.runner.active["routines", "uir"] = object()        # the process has not exited yet
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator("[data-recipe]")
    expect(card).to_have_count(1)
    note = card.locator("[data-recipe-blocked]")
    expect(note).to_have_count(1)
    expect(note).to_contain_text("still winding down")
    expect(card.get_by_role("button", name="apply it")).to_be_disabled()
    expect(card.get_by_role("button", name="discard")).to_be_enabled()


def test_a_finished_proposing_run_is_still_offered_the_click(ui, ui_page):
    """The other half of the same rule: disabled exactly when the server would refuse, so a
    finished run's card is unchanged and carries no blocked line at all.
    """
    _queue(ui)
    ui.seed_run("uir", "20261025-140000", "finished")
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator("[data-recipe]")
    expect(card).to_have_count(1)
    expect(card.get_by_role("button", name="apply it")).to_be_enabled()
    expect(card.get_by_role("button", name="edit", exact=True)).to_be_enabled()
    expect(card.locator("[data-recipe-blocked]")).to_have_count(0)


def test_several_revisions_are_all_listed(ui, ui_page):
    _queue(ui, lines=(LINE, "main.md — drop the duplicate recheck step"))
    ui.seed_run("uir", "20261025-140000", "finished")
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator("[data-recipe]")
    expect(card).to_contain_text("proposes 2 revisions to its own recipe")
    expect(card.locator("[data-recipe-line]")).to_have_count(2)


def test_a_card_whose_row_has_left_the_store_leaves_instead_of_handing_the_click_back(ui,
                                                                                     ui_page):
    """F986. The row is GONE from the pending store — discarded in another tab, or consumed —
    and the rendered card had no way to learn it: the operator clicked `apply it`, read the
    route's 404, clicked again 29 s later and read the identical 404, because the catch
    re-enabled the button every time. A click the server can only ever refuse is not a click to
    hand back, so a 404 reloads the band and the card goes.
    """
    pid = _queue(ui)
    ui.seed_run("uir", "20261025-140000", "finished")
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator("[data-recipe]")
    expect(card).to_have_count(1)
    expect(card.get_by_role("button", name="apply it")).to_be_enabled()
    # it leaves the store behind the rendered card's back — nothing re-renders the band on its
    # own, so the card can only go if the failed click itself reloads it
    (ui.routines / ".control" / "pending-creations" / f"{pid}.json").unlink()
    ui_page.get_by_role("button", name="apply it").click()
    expect(ui_page.locator("[data-recipe]")).to_have_count(0)
    expect(ui_page.locator(".q-group-head", has_text="recipe revisions")).to_have_count(0)


def test_a_failure_that_is_not_a_missing_row_still_leaves_the_button_usable(ui, ui_page):
    """The other half of F986's distinction, and the reason it is not a blanket: a 500 (or a
    dropped connection) says nothing about whether the row is still there — it is, and the
    retry is legitimate. So that click behaves as it always did: a toast, and the controls
    handed back.
    """
    _queue(ui)
    ui.seed_run("uir", "20261025-140000", "finished")

    def refuse(route):
        route.fulfill(status=500, content_type="application/json",
                      body=json.dumps({"detail": "the resume could not be armed"}))

    ui_page.route("**/api/pending-creations/*/revise", refuse)
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator("[data-recipe]")
    expect(card).to_have_count(1)
    ui_page.get_by_role("button", name="apply it").click()
    expect(ui_page.locator("#toast")).to_contain_text("the resume could not be armed")
    expect(ui_page.locator("[data-recipe]")).to_have_count(1)        # the row is still there
    expect(card.get_by_role("button", name="apply it")).to_be_enabled()
    expect(card.get_by_role("button", name="edit", exact=True)).to_be_enabled()
