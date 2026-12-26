"""One guard owns what a failed click means on the cards of the pending band
(views/decisions/band-card.js): a 404 says the row has left the store, so the card goes; any other
failure hands the control back."""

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
        # not "retire it", which asks for a confirmation before it posts anything
        "[data-goal]", "not yet"),
    "owed": ("owed-obligation", {
        "routine": "uir", "id": "b17", "from_run": "uir:1", "text": "video 1 is approved",
        "quote": "approve it", "remains": "the new cut needs your listen",
        "since": "2026-10-26", "waits_since": "2026-11-10", "days": 24},
        "[data-owed]", "still wanted"),
    "recipe": ("recipe-revision", {
        "lines": ["main.md — tighten step 2"], "run_id": "uir:20260827-030000"},
        "[data-recipe]", "apply it"),
    "unowned": ("unowned-report", {
        "report": "R2044", "title": "nobody owns deploying the Steward kit", "from": "uir",
        "to": "", "days": 23, "suggest": ["uir"]},
        "[data-unowned]", "close it"),
}

PID = "pc-20260827-030000-aaaaaa"


def _seed(ui, kind, fields):
    if kind == "recipe-revision":           # applied by resuming the run that proposed it
        ui.seed_run("uir", "20260827-030000", "finished")
    atomic_write_json(ui.routines / ".control" / "pending-creations" / f"{PID}.json", {
        "id": PID, "kind": kind, "routine": "uir", "run_id": fields.get("run_id", ""),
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


@pytest.mark.parametrize("name", sorted(CARDS))
def test_a_card_whose_row_left_the_store_leaves_on_every_surface(ui, ui_page, name):
    """The row went behind the card's back, in another tab or with the run it belonged to. A click
    the server can only ever refuse is not one to hand back, so the failed click reloads the band.
    """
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


@pytest.mark.parametrize(("name", "verb"), [("creation", "materialize"), ("recipe", "revise")])
def test_a_failure_that_is_not_a_missing_row_hands_the_control_back(ui, ui_page, name, verb):
    """A server error says nothing about whether the row is still there: it is, and the retry is
    legitimate."""
    kind, fields, where, button = CARDS[name]
    _seed(ui, kind, fields)
    ui_page.route(
        f"**/api/pending-creations/*/{verb}",
        lambda route: route.fulfill(status=500, content_type="application/json",
                                    body=json.dumps({"detail": "it blew up on the way"})))
    ui_page.goto(f"{ui.url}/#/questions")
    ui_page.get_by_role("button", name=button).click()

    expect(ui_page.locator("#toast")).to_contain_text("it blew up on the way")
    expect(ui_page.locator(where).first).to_have_count(1)
    expect(ui_page.get_by_role("button", name=button)).to_be_enabled()
