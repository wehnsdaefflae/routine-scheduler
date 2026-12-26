"""What a run proposed and may not do itself waits on the Decisions page: one click creates it, and
discarding tells the routine that proposed it. A library-drift record shares the queue and creates
nothing."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from helpers import PRODUCES
from rsched.core.paths import atomic_write_json
from ui_helpers import confirm_modal


def _queue(ui, *, pid="pc-20260827-030000-aaaaaa", kind="create_routine", routine="uir",
           fields=None, summary="routine 'fau-comms-steward' from pattern 'general-task'",
           run_id=None):
    """File one record in the queue the band reads; `fields` is what its kind carries."""
    atomic_write_json(ui.routines / ".control" / "pending-creations" / f"{pid}.json", {
        "id": pid, "kind": kind, "routine": routine,
        "run_id": f"{routine}:20260827-030000" if run_id is None else run_id,
        "created_at": "2026-08-27T03:00:00+02:00", "summary": summary,
        "fields": fields if fields is not None else {
            "slug": "fau-comms-steward", "name": "FAU comms steward",
            "instruction": "Watch the comms inbox and stage replies for review.",
            "workflow": "general-task", "produces": PRODUCES}})
    return pid


def _standing(ui) -> list:
    """The records still waiting for a decision."""
    return list((ui.routines / ".control" / "pending-creations").glob("pc-*.json"))


def test_band_shows_the_proposal_with_what_would_be_created(ui, ui_page):
    """The instruction and the outcome the routine would be BORN with are what is approved, so they
    are on the card."""
    _queue(ui)
    ui_page.goto(f"{ui.url}/#/questions")
    band = ui_page.locator(".q-group-head", has_text="queued creations")
    expect(band).to_be_visible()
    expect(ui_page.locator(".card", has_text="create routine")).to_contain_text(
        "fau-comms-steward")
    expect(ui_page.locator(".card", has_text="create routine")).to_contain_text("proposed by uir")
    # the instruction the routine would be BORN with is what matters before approving
    ui_page.get_by_text("what would be created").click()
    expect(ui_page.locator("pre.doc")).to_contain_text("Watch the comms inbox")
    # …and, before it, what the routine exists to produce — its outcome contract
    expect(ui_page.locator("[data-produces]")).to_contain_text("replies · count · higher")


def test_create_it_materializes_and_clears_the_row(ui, ui_page):
    """The routine exists afterwards, and the proposer learns of it from the message its next run
    reads."""
    _queue(ui)
    ui_page.goto(f"{ui.url}/#/questions")
    ui_page.get_by_role("button", name="create it").click()
    expect(ui_page.locator("#toast")).to_contain_text("fau-comms-steward")
    expect(ui_page.locator(".q-group-head", has_text="queued creations")).to_be_hidden()

    made = ui.routines / "fau-comms-steward"
    assert (made / "routine.yaml").is_file() and (made / "main.md").is_file()
    # the proposing routine learns the outcome the ordinary way — a message its next run drains
    msg = next((ui.routines / "uir" / "inbox").glob("msg-pending-*.json"))
    assert "approved and materialized" in json.loads(msg.read_text())["text"]


def test_discard_confirms_then_tells_the_proposer(ui, ui_page):
    """Nothing is created and the proposer is told, so its next run stops waiting."""
    _queue(ui)
    ui_page.goto(f"{ui.url}/#/questions")
    ui_page.get_by_role("button", name="discard").click()
    dlg = ui_page.locator(".modal-overlay")
    expect(dlg).to_contain_text("uir is told")
    dlg.get_by_role("button", name="discard").click()

    expect(ui_page.locator(".q-group-head", has_text="queued creations")).to_be_hidden()
    assert not (ui.routines / "fau-comms-steward").exists()
    msg = next((ui.routines / "uir" / "inbox").glob("msg-pending-*.json"))
    assert "discarded" in json.loads(msg.read_text())["text"]


def test_a_cancelled_discard_does_nothing_and_says_nothing(ui, ui_page):
    """Cancelling is a choice and not a failure: no error, and both cards keep working."""
    _queue(ui)
    _queue(ui, pid="pc-20260827-040000-cccccc", kind="recipe-revision",
           fields={"lines": ["main.md — tighten step 2"]})
    ui_page.goto(f"{ui.url}/#/questions")
    discards = ui_page.get_by_role("button", name="discard")
    expect(discards).to_have_count(2)
    for i in range(2):
        discards.nth(i).click()
        confirm_modal(ui_page, "cancel")
        expect(ui_page.locator(".modal-overlay")).to_have_count(0)
        expect(discards.nth(i)).to_be_enabled()         # the act is over, whatever it reported
        # read once: a retrying assertion would outwait an error toast and pass
        assert not ui_page.locator("#toast").is_visible(), ui_page.locator("#toast").inner_text()
    assert len(_standing(ui)) == 2


def test_the_header_badge_counts_a_standing_proposal_until_it_is_decided(ui, ui_page):
    """A proposal waits on a person exactly as a question does, and deciding it takes it off the
    badge at once."""
    _queue(ui)
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator("#q-badge")).to_have_text("1")
    ui_page.get_by_role("button", name="discard").click()
    ui_page.locator(".modal-overlay").get_by_role("button", name="discard").click()
    expect(ui_page.locator("#q-badge")).to_be_hidden()


def test_a_lane_proposal_reads_as_a_lane_change(ui, ui_page):
    """The other kind a run may propose names the change and the lane."""
    _queue(ui, kind="manage_lane", summary="create lane 'FAU comms'",
           fields={"verb": "create", "name": "FAU comms", "members": ["uir"]})
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".card", has_text="lane:")
    expect(card).to_contain_text("create")
    expect(card).to_contain_text("FAU comms")


def test_no_proposals_means_no_band_at_all(ui, ui_page):
    """An empty queue draws no heading."""
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".q-group-head", has_text="queued creations")).to_be_hidden()


def test_a_library_drift_record_gets_its_own_band_and_no_create_button(ui, ui_page):
    """Nobody proposed a drift record and nothing can create one: the card names the gap and the
    commit that opened it, points at the routine, and is dismissed for good without a message."""
    _queue(ui, kind="library-drift", run_id="",
           summary="uir: secret:ZULIP_API_KEY — needed by zulip",
           fields={"entity": "uir:secret:ZULIP_API_KEY", "head": "abc12345deadbeef",
                   "gap": "uir|secret:ZULIP_API_KEY|absent|needed by zulip",
                   "trigger": "Opened by 9f31ab77 (zulip: require a key), which changed "
                              "the zulip util",
                   "node": {"id": "secret:ZULIP_API_KEY", "state": "absent",
                            "severity": "blocks", "why": "needed by zulip",
                            "source": {"utils": ["zulip"]},
                            "effect": "not in the secrets store — the call runs without it"}})
    ui_page.goto(f"{ui.url}/#/questions")

    band = ui_page.locator(".q-group-head", has_text="library drift")
    expect(band).to_be_visible()
    card = ui_page.locator("[data-drift]")
    expect(card).to_contain_text("uir")
    expect(card).to_contain_text("secret:ZULIP_API_KEY")
    expect(card).to_contain_text("needed by zulip")
    # the fix lives on the routine, so that is where the record points — and nothing here
    # pretends the record can be materialized
    expect(card.get_by_role("link", name="open the routine")).to_have_attribute(
        "href", "#/routine/uir")
    expect(ui_page.get_by_role("button", name="create it")).to_have_count(0)

    # the commit that OPENED the gap, never merely the newest one
    expect(card).to_contain_text("Opened by 9f31ab77")
    expect(card).to_contain_text("which changed the zulip util")
    expect(card).not_to_contain_text("after abc12345")

    card.get_by_role("button", name="dismiss").click()
    expect(ui_page.locator("[data-drift]")).to_have_count(0)
    assert _standing(ui) == []
    # nobody is messaged: the routine is the one the drift BROKE, not a proposer
    assert list((ui.routine_dir("uir") / "inbox").glob("msg-pending-*.json")) == []
    # …and the answer is WRITTEN DOWN, so the next library commit does not ask it again
    settled = json.loads((ui.routines / ".control" / "library-drift-settled.json")
                         .read_text(encoding="utf-8"))["settled"]
    assert list(settled) == ["uir|secret:ZULIP_API_KEY|absent|needed by zulip"]


def test_two_gaps_from_one_commit_are_one_card(ui, ui_page):
    """The watcher files one record per gap. One commit is one event to the reader, so its gaps
    share a card and one dismissal settles them."""
    for n, ent in enumerate(["secret:ZULIP_API_KEY", "util:zulip"]):
        _queue(ui, pid=f"pc-20260828-04000{n}-cccccc", kind="library-drift", run_id="",
               summary=f"uir: {ent}", fields={
                   "entity": f"uir:{ent}", "head": "faf62a6d99",
                   "node": {"id": ent, "severity": "blocks", "why": "held, but not switched on",
                            "effect": "it fails closed"}})
    ui_page.goto(f"{ui.url}/#/questions")

    card = ui_page.locator("[data-drift]")
    expect(card).to_have_count(1)
    expect(card).to_have_attribute("data-drift-count", "2")
    expect(card).to_contain_text("lost 2 permissions")
    # the heading counts what the reader decides: cards, not the records behind one
    heading = ui_page.locator(".q-group-head", has_text="Library drift")
    expect(heading.locator(".q-group-count")).to_have_text("1")
    expect(card).to_contain_text("faf62a6d")
    # both gaps are named on the one card — grouping folds the duplication, not the content
    expect(card).to_contain_text("secret:ZULIP_API_KEY")
    expect(card).to_contain_text("util:zulip")

    # and one dismissal settles the whole event, which is what the reader means by it
    card.get_by_role("button", name="dismiss all 2").click()
    expect(ui_page.locator("[data-drift]")).to_have_count(0)
    assert _standing(ui) == []
