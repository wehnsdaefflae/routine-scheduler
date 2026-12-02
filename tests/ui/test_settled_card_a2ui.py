"""The SETTLED RECEIPT rendered through A2UI — D321 step 2, in the browser, where the claim can actually be made: the answered card's body is a surface drawn by the protocol's renderer rather than DOM built by hand, its revise affordance is a host-catalog component whose click swaps the receipt for the revision editor as a `deleteSurface` plus a fresh `createSurface` (the host catalog has no conditional visibility on purpose), the revision box the card lends the surface through a `HostSlot` keeps its contract identity (`class="answer-input"`, `data-persist="revise-<qid>"`) and survives the repaint the save lock causes with its typed text in it, the one-revision-in-flight lock travels as DATA so both controls that could dispose of the editor go dead together, and the revision still reaches `POST /api/questions/{qid}/revise` — the one writer of an amendment, which a surface that posted its own body would have replaced.
"""

from __future__ import annotations

import re

from playwright.sync_api import expect

from rsched.engine import inbox

from .conftest import until
from .helpers import hold_requests, release

QID = "q-20261202-090000-1"
REVISE = re.compile(rf"/api/questions/{QID}/revise$")


def _answered(ui, ui_page):
    """Seed one decision, answer it on the page, and let a run CONSUME the answer — the state
    the receipt exists for (F525): your words are gone from the inbox and still on the page."""
    ui.seed_question("uir", QID, "Which way should the receipt render?")
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item").first
    expect(card).to_be_visible()
    card.locator("textarea.answer-input").fill("through the protocol")
    card.get_by_role("button", name="answer", exact=True).click()
    expect(card).to_contain_text("answered")
    until((ui.routines / "uir" / "inbox" / f"answer-{QID}.json").exists, what="the answer file")
    inbox.collect_deferred_answers(
        ui.routines / "uir", ui.routines / "uir" / "runs" / "20261202-090500" / "consumed")
    ui_page.reload()
    settled = ui_page.locator(".question-item.answered").first
    expect(settled).to_be_visible()
    return settled


def test_the_settled_receipt_is_drawn_by_the_protocols_renderer(ui, ui_page):
    """The conversion itself, asserted on the surface the operator reads his own answer back on:
    the receipt's body is an `.a2-surface`, the words he said and what became of them are drawn
    components of the host catalog rather than hand-built DOM, and the one affordance that still
    applies is a drawn button — with no render error anywhere on the card."""
    settled = _answered(ui, ui_page)
    surface = settled.locator(".a2-surface")
    expect(surface).to_have_count(1)
    expect(surface.locator(".flow-note")).to_have_count(1)
    expect(surface).to_contain_text("through the protocol")
    expect(surface).to_contain_text("read by the run that asked")
    revise = surface.locator("button.a2-node")
    expect(revise).to_have_count(1)
    expect(revise).to_have_text("revise")
    expect(settled.locator(".a2-error")).to_have_count(0)


def test_revising_swaps_the_part_and_keeps_the_fields_contract(ui, ui_page):
    """A receipt that becomes an editor is a PART SWAP, and the field it swaps in is the card's
    own node. Both halves are asserted: the surface is still one surface after the swap (a
    `deleteSurface` plus a fresh `createSurface`, not a second renderer mounted beside the
    first), and the box carries the two attributes six surfaces and the phone layout rule read
    it by — its class sizes it, its `data-persist` is the key its draft is kept under."""
    settled = _answered(ui, ui_page)
    settled.get_by_role("button", name="revise").click()
    box = settled.locator(f'textarea.answer-input[data-persist="revise-{QID}"]')
    expect(box).to_have_count(1)
    expect(box).to_have_value("through the protocol")
    expect(settled.locator(".a2-surface")).to_have_count(1)
    expect(settled.get_by_role("button", name="save revision")).to_have_count(1)
    expect(settled.get_by_role("button", name="cancel")).to_have_count(1)
    expect(settled.get_by_role("button", name="revise")).to_have_count(0)
    expect(settled.locator(".a2-error")).to_have_count(0)
    # cancel puts the receipt back — the swap is reversible, which is what makes it a part and
    # not a one-way transition
    settled.get_by_role("button", name="cancel").click()
    expect(settled.get_by_role("button", name="revise")).to_have_count(1)
    expect(settled.locator(".a2-surface")).to_contain_text("through the protocol")


def test_the_save_repaint_leaves_the_cards_own_revision_box_alone(ui, ui_page):
    """WHY THE CONVERSION COULD KEEP ITS CONTRACT, measured rather than argued. The renderer
    repaints a whole surface on every write to the data model, so an A2UI-drawn `TextField`
    would be a new element after the save lock is written — losing a half-typed amendment and
    its caret. The box is lent through a host slot instead: this marks the live element, holds
    the revise POST open so the `/saving` write repaints the surface mid-flight, and asserts the
    very same node is still there with the typed text in it, while both controls that could
    dispose of the editor are dead because of that one write rather than a loop over buttons."""
    settled = _answered(ui, ui_page)
    settled.get_by_role("button", name="revise").click()
    box = settled.locator(f'textarea[data-persist="revise-{QID}"]')
    expect(box).to_have_count(1)
    box.fill("through the protocol, and the receipt too")
    ui_page.evaluate(f"""() => document
        .querySelector('textarea[data-persist="revise-{QID}"]')
        .setAttribute('data-same-node', 'yes')""")
    held = hold_requests(ui_page, REVISE)
    settled.get_by_role("button", name="save revision").click()
    until(lambda: held, what="the revise POST", page=ui_page)
    same = settled.locator('textarea[data-same-node="yes"]')
    expect(same).to_have_count(1)
    expect(same).to_have_value("through the protocol, and the receipt too")
    expect(settled.get_by_role("button", name="save revision")).to_be_disabled()
    expect(settled.get_by_role("button", name="cancel")).to_be_disabled()
    release(ui_page, REVISE, held)
    # And the amendment lands where a run reads it: the one writer of a revision is the card's
    # own call, never the surface. The card says so TWICE — the save restates the band in place,
    # and the shared questions store repaints the card from the server a moment later — so the
    # assertion is on the statement rather than on whichever of the two moments it catches
    # (`test_answer_survives_and_revises.py` reads it the same way, for the same reason).
    expect(settled.locator(".a2-surface")).to_contain_text(re.compile(r"→ inbox.*next run"))
    until(lambda: (ui.routines / "uir" / "inbox" / f"answer-{QID}.json").exists(),
          what="the revision queued for the next run")


def test_a_withdrawn_receipt_draws_its_reason_and_no_revise_control(ui, ui_page):
    """F943, through the converted surface: a card its own routine took back carries no answer,
    so the reason stands where the answer would be and the revise control is ABSENT — revising
    an answer nobody gave would put words in the operator's mouth, and the route refuses it
    anyway. The part the surface draws is what enforces that, so it is asserted on the drawn
    surface rather than on the card's prose."""
    ui.seed_question("uir", "q-20261202-090000-2", "A question its routine took back",
                     extra={"withdrawn": True, "retracted": {"at": "20261202-090100"}})
    ui_page.goto(f"{ui.url}/#/questions")
    settled = ui_page.locator(".question-item.answered").first
    expect(settled).to_be_visible()
    surface = settled.locator(".a2-surface")
    expect(surface).to_have_count(1)
    expect(surface).to_contain_text("retracted by the routine that asked")
    expect(settled.get_by_role("button", name="revise")).to_have_count(0)
    expect(settled.locator(".a2-error")).to_have_count(0)
