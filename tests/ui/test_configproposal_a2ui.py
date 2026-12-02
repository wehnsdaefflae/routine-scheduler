"""The CONFIG PROPOSAL rendered through A2UI — D321 step 2, in the browser, where the claim can actually be made: the dashed band on a decision card is a surface drawn by the protocol's renderer rather than DOM built by hand, its `approve & apply` is a host-catalog component whose click is an agent event the HOST routes, and everything that makes the bridge trustworthy stayed in the host — the PATCH itself, the honesty gate that verifies every key it sent against the endpoint's own `updated` list (R102: a field an endpoint does not support is dropped server-side, and a proposal that reported success anyway is the defect that gate exists for), and the applied receipt that replaces the band. The one-apply-in-flight lock travels as DATA, because a drawn button is a new element after every write to the data model, and a proposal with no route to patch draws read-only instead of offering a button that would 404.
"""

from __future__ import annotations

import json
import re

from playwright.sync_api import expect

from rsched.paths import atomic_write_json, read_yaml

from .conftest import until
from .helpers import hold_requests, release, visible_toast

PATCH_UIR = re.compile(r"/api/routines/uir$")


def test_the_proposal_band_is_drawn_by_the_protocols_renderer(ui, ui_page):
    """The conversion itself, on the band the operator approves a config change in: an
    `.a2-surface` inside the proposal's own node, the band still the console's dashed
    `flow-note` with the patch as its direct child (the rule that gives a patch block the full
    width of the band at phone width selects exactly that), the apply control a drawn component
    — and the patch text itself still readable, because a config change is read as a whole."""
    ui.seed_question("uir", "q-20261202-100000-1", "Raise the turn budget to 91?",
                     extra={"config_patch": {"budgets": {"max_turns": 91}}})
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item", has_text="Raise the turn budget to 91").first
    expect(card).to_be_visible()
    band = card.locator('[data-config-proposal="q-20261202-100000-1"]')
    expect(band).to_have_count(1)
    surface = band.locator(".a2-surface")
    expect(surface).to_have_count(1)
    note = surface.locator(".flow-note")
    expect(note).to_have_count(1)
    expect(note.locator("> pre.doc")).to_have_count(1)
    expect(note).to_contain_text("a run can't edit routine.yaml")
    expect(note).to_contain_text("max_turns")
    apply_btn = surface.locator("button.a2-node")
    expect(apply_btn).to_have_count(1)
    expect(apply_btn).to_have_text("approve & apply")
    expect(card.locator(".a2-error")).to_have_count(0)


def test_the_drawn_control_still_patches_through_the_host(ui, ui_page):
    """The gesture is an agent EVENT and the PATCH is the host's: clicking the drawn control
    reaches `PATCH /api/routines/{slug}` and the change lands in that routine's own
    routine.yaml. The surface patches nothing — one writer of a config change, which is the
    invariant this whole campaign is held to."""
    ui.seed_question("uir", "q-20261202-100000-2", "Raise the turn budget to 92?",
                     extra={"config_patch": {"budgets": {"max_turns": 92}}})
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item", has_text="Raise the turn budget to 92").first
    expect(card).to_be_visible()
    with ui_page.expect_request(
            lambda r: r.method == "PATCH" and r.url.endswith("/api/routines/uir")) as sent:
        card.get_by_role("button", name="approve & apply").click()
    assert sent.value.post_data_json == {"budgets": {"max_turns": 92}}, sent.value.post_data_json
    # The FILE is the claim, not the card's receipt. Applying files a real answer (R2778), so
    # the shared store repaints this card through the settled branch a moment later, which
    # rebuilds the proposal from the server record — and the transient "applied" note is gone by
    # then. `test_config_bridge.py` reads it the same way, for the same reason.
    until(lambda: read_yaml(ui.routines / "uir" / "routine.yaml")
          .get("budgets", {}).get("max_turns") == 92, what="the routine patch")
    expect(card).to_contain_text("approved & applied the proposed config change")


def test_the_honesty_gate_still_refuses_a_key_the_endpoint_dropped(ui, ui_page):
    """R102, through the converted surface — the guard that makes this bridge trustworthy. A
    field an endpoint does not support is dropped SERVER-SIDE with a 200, so the band verifies
    every key it sent against the endpoint's own `updated` list before telling the operator (and
    the asking run) that the change is live. The endpoint is made to drop the key here, because
    that is the only way to put the gate under load on demand: the apply must then report the
    refusal and leave the band offering its control, never write an applied receipt."""
    ui.seed_question("uir", "q-20261202-100000-3", "Raise the turn budget to 93?",
                     extra={"config_patch": {"budgets": {"max_turns": 93}}})
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item", has_text="Raise the turn budget to 93").first
    expect(card).to_be_visible()
    ui_page.route(PATCH_UIR, lambda route: route.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"ok": True, "updated": []})))
    card.get_by_role("button", name="approve & apply").click()
    expect(visible_toast(ui_page)).to_contain_text("not applicable to a routine")
    expect(card).not_to_contain_text("the config change was applied")
    # the band is still there, still offering the one control that applies it
    band = card.locator('[data-config-proposal="q-20261202-100000-3"]')
    expect(band.locator(".a2-surface")).to_have_count(1)
    expect(band.get_by_role("button", name="approve & apply")).to_be_enabled()
    ui_page.unroute(PATCH_UIR)


def test_the_apply_lock_travels_as_data_so_the_drawn_control_goes_dead(ui, ui_page):
    """A drawn button is a NEW element after every write to the data model, so a lock held on
    the element would be dropped by the first repaint — and a second click would send a second
    PATCH. The lock is therefore `/applying` in the surface's data model: this holds the PATCH
    open and asserts the drawn control is disabled while it is in flight."""
    ui.seed_question("uir", "q-20261202-100000-4", "Raise the turn budget to 94?",
                     extra={"config_patch": {"budgets": {"max_turns": 94}}})
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item", has_text="Raise the turn budget to 94").first
    expect(card).to_be_visible()
    held = hold_requests(ui_page, PATCH_UIR)
    card.get_by_role("button", name="approve & apply").click()
    until(lambda: held, what="the config PATCH", page=ui_page)
    expect(card.get_by_role("button", name="approve & apply")).to_be_disabled()
    release(ui_page, PATCH_UIR, held)
    # The FILE, not the band's transient receipt: applying files a real answer, so the shared
    # store repaints this card through the settled branch a moment later and the receipt is gone
    # by then — asserted on, it passes or fails on which side of that repaint the check lands.
    until(lambda: read_yaml(ui.routines / "uir" / "routine.yaml")
          .get("budgets", {}).get("max_turns") == 94, what="the patch applied after the lock")


def test_a_proposal_with_no_route_draws_read_only(ui, ui_page):
    """A detached task / clarify workspace has no config to patch, so there is no route to
    offer: the band states that in prose and draws NO control. The composition says it, rather
    than a button that would 404 — which is what the operator met before this surface existed."""
    pending = ui.routines / "uir" / "questions" / "pending"
    pending.mkdir(parents=True, exist_ok=True)
    atomic_write_json(pending / "q-20261202-100000-5.json", {
        "qid": "q-20261202-100000-5", "question": "Raise the budget for this one-shot task?",
        "mode": "deferred", "type": "text", "options": [], "default": "",
        "asked": "20261202-100000", "background": True,
        "config_patch": {"budgets": {"max_turns": 95}}})
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item", has_text="one-shot task").first
    expect(card).to_be_visible()
    band = card.locator('[data-config-proposal="q-20261202-100000-5"]')
    expect(band.locator(".a2-surface")).to_have_count(1)
    expect(band).to_contain_text("has no config to patch")
    expect(band.locator("button")).to_have_count(0)
    expect(band.locator(".a2-error")).to_have_count(0)
