"""D324 — ONE guard owns what a 404 means on the pending band, and every card on it obeys. F986 shipped the distinction on one card: the route answers 404 exactly when the row has left the pending store, so the click can only ever be refused and the band must reload instead of handing the control back. Five sibling cards kept treating every non-2xx identically, which is five places the predicate could drift; the operator ruled for a single shared helper (`static/views/decisions/vanished-row.js`) that all of them call. Under test is the behaviour on EACH surface — the row is deleted behind the rendered card's back, the click lands, and the card leaves rather than re-enabling — plus the other half of the distinction, that a failure which is not a missing row still hands the control back."""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

from helpers import PRODUCES
from rsched.core.paths import atomic_write_json
from rsched.engine.goals import obligations

#: One record per card kind on the band: (the kind, the fields it needs to render, the locator
#: that finds its card, the button whose click reaches the route). Read off each kind's own
#: existing browser test rather than invented, so a card that renders here renders in production.
CARDS = {
    "creation": ("create_routine", {
        "slug": "fau-comms-steward", "name": "FAU comms steward",
        "instruction": "Watch the comms inbox and stage replies for review.",
        "workflow": "general-task", "produces": PRODUCES}, ".card", "create it"),
    "drift": ("library-drift", {
        "entity": "uir:secret:ZULIP_API_KEY", "head": "abc12345deadbeef",
        "gap": "uir|secret:ZULIP_API_KEY|absent|needed by zulip",
        "trigger": "Opened by 9f31ab77 (zulip: require a key), which changed the zulip util",
        "node": {"id": "secret:ZULIP_API_KEY", "state": "absent", "severity": "blocks",
                 "why": "needed by zulip", "source": {"utils": ["zulip"]},
                 "effect": "not in the secrets store — the call runs without it"}},
        "[data-drift]", "dismiss"),
    "goal": ("goal-reached", {
        "outcomes": [{"id": "g1", "text": "the mirror is complete", "judge": "run",
                      "met": True, "met_run": "uir:20260905-080000", "disputed": ""}],
        "until": "", "why": "every outcome of its finish line is reached"},
        # "not yet" rather than "retire it": retiring opens a confirm dialog first, so that
        # click never reaches the route at all. Both gestures go through the same `act`, so
        # the one that posts directly is the one that exercises the guard.
        "[data-goal]", "not yet"),
    "owed": ("owed-obligation", {
        "routine": "uir", "id": "b17", "from_run": "uir:1", "text": "video 1 is approved",
        "quote": "approve it", "remains": "the new cut needs your listen",
        "since": "2026-10-26", "waits_since": "2026-11-10", "days": 24},
        "[data-owed]", "still wanted"),
    "unowned": ("unowned-report", {
        "report": "R2044", "title": "nobody owns deploying the Steward kit", "from": "uir",
        "to": "", "days": 23, "suggest": ["uir"]},
        "[data-unowned]", "close it"),
}

PID = "pc-20260827-030000-aaaaaa"


def _seed(ui, kind, fields):
    d = ui.routines / ".control" / "pending-creations"
    d.mkdir(parents=True, exist_ok=True)
    atomic_write_json(d / f"{PID}.json", {
        "id": PID, "kind": kind, "routine": "uir", "run_id": "",
        "created_at": "2026-08-27T03:00:00+02:00",
        "summary": "uir proposed this and it is the operator's to decide",
        "fields": fields})
    # the owed card reads the obligation itself, so its routine must carry the open row
    if kind == "owed-obligation":
        atomic_write_json(ui.routines / "uir" / obligations.FILE, {"open": [
            {"id": "b17", "text": "video 1 is approved", "quote": "approve it",
             "since": "2026-10-26", "from_run": "uir:1",
             "remains": "the new cut needs your listen", "waits": "operator",
             "waits_since": "2026-11-10"}]})
    return PID


@pytest.mark.ui
@pytest.mark.parametrize("name", sorted(CARDS))
def test_a_card_whose_row_left_the_store_leaves_on_every_surface(ui, ui_page, name):
    """The guard's whole claim, once per card: the row goes behind the rendered card's back —
    discarded in another tab, or consumed by the run it belonged to — and nothing re-renders the
    band on its own, so the card can only go if the failed click itself reloads it."""
    kind, fields, where, button = CARDS[name]
    _seed(ui, kind, fields)
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(where)
    expect(card.first).to_have_count(1)
    expect(ui_page.get_by_role("button", name=button).first).to_be_enabled()

    (ui.routines / ".control" / "pending-creations" / f"{PID}.json").unlink()
    ui_page.get_by_role("button", name=button).first.click()

    expect(ui_page.locator(where)).to_have_count(0)
    expect(ui_page.locator("#toast")).to_contain_text("no longer there")


@pytest.mark.ui
def test_a_failure_that_is_not_a_missing_row_still_hands_the_control_back(ui, ui_page):
    """The other half, and the reason the guard is not a blanket: a 500 says nothing about
    whether the row is still there — it is, and the retry is legitimate — so that click behaves
    as it always did, with a toast and the control usable again."""
    kind, fields, where, button = CARDS["creation"]
    _seed(ui, kind, fields)
    ui_page.route(
        "**/api/pending-creations/*/materialize",
        lambda route: route.fulfill(status=500, content_type="application/json",
                                    body=json.dumps({"detail": "the scaffold blew up"})))
    ui_page.goto(f"{ui.url}/#/questions")
    ui_page.get_by_role("button", name=button).click()

    expect(ui_page.locator("#toast")).to_contain_text("the scaffold blew up")
    expect(ui_page.locator(where).first).to_have_count(1)
    expect(ui_page.get_by_role("button", name=button)).to_be_enabled()
