"""Who may dispose of a report, and when one stands settled: only the routine it was delivered to
answers it, one reply can settle many, and a reply that ends the thread asks for none back."""

from __future__ import annotations

import pytest

from helpers import seed_reports
from report_fleet import FINDER, MENDER, TRIAGE, ReportFleet
from rsched.engine.observations.render import format_observation
from rsched.messages.reports.threads import disposable, owner_of


@pytest.fixture
def fleet(tmp_path):
    return ReportFleet(tmp_path)


def test_a_report_is_open_then_in_progress_then_settled(fleet):
    """Filed, in its owner's prompt, answered. The answer names itself on the row, and is a new
    open report of its own until somebody ends the exchange."""
    fleet.report(TRIAGE, target=MENDER)
    item = fleet.items()["R1"]
    assert (item["type"], item["origin"]["routine"], item["to"]) == ("report", TRIAGE, MENDER)
    assert item["status"] == "open"
    fleet.read_inbox(MENDER)
    assert fleet.status("R1") == ["in_progress"]
    fleet.report(MENDER, "fixed it", target=TRIAGE, answers=" r1 ")
    items = fleet.items()
    assert fleet.rows()["R2"]["answers"] == items["R2"]["answers"] == "R1"
    assert items["R1"]["answered_by"] == "R2" and "R1" in items["R2"]["refs"]
    assert fleet.status("R1", "R2") == ["settled", "open"]


@pytest.mark.parametrize(("disposal", "head"), [
    ({"answers": "R1"}, "answering R1 — closes the exchange, no reply needed"),
    ({"settles": ["R1"]}, "settles R1 — no reply needed"),
])
def test_a_closing_reply_settles_itself_and_owes_nothing(fleet, disposal, head):
    """Or every answer would need one more answer. It is delivered all the same, so the sender
    learns the outcome, and answering it anyway changes nothing."""
    fleet.report(TRIAGE, target=MENDER)
    fleet.read_inbox(MENDER)
    fleet.report(MENDER, "fixed it", target=TRIAGE, closes=True, **disposal)
    assert fleet.status("R1", "R2") == ["settled", "settled"]
    assert fleet.items()["R2"]["closes"] is True
    (message,) = fleet.read_inbox(TRIAGE)
    assert message["closes"] is True and head in message["text"]
    assert fleet.rows()["R2"]["delivered"]
    assert fleet.loop(TRIAGE).ctx.reports_open == []
    fleet.report(TRIAGE, "ack", target=MENDER, answers="R2")
    assert fleet.status("R2") == ["settled"]


def test_one_reply_settles_every_row_it_names(fleet):
    """`answers` holds one id. Work that disposed of three would otherwise leave two to age, and
    hold the run's finish on them. The sender is told which of its rows went."""
    for _ in range(3):
        fleet.report(TRIAGE, target=MENDER)
    fleet.read_inbox(MENDER)
    obs = fleet.report(MENDER, "all three done", target=TRIAGE, answers="R1",
                       settles=["R2", "R3"], closes=True)
    assert obs["settles"] == ["R2", "R3"]
    items = fleet.items()
    assert [items[i]["answered_by"] for i in ("R1", "R2", "R3")] == ["R4"] * 3
    assert fleet.status("R1", "R2", "R3") == ["settled"] * 3
    assert fleet.loop(MENDER).ctx.reports_open == []
    assert "settles R2, R3" in fleet.read_inbox(TRIAGE)[0]["text"]


# ---- who may dispose of it -------------------------------------------------------------------

def test_a_sender_cannot_retire_its_own_unread_report(fleet):
    """It would vanish from every open view without anybody having read it."""
    fleet.report(FINDER, "web-request clobbers --out")
    obs = fleet.report(FINDER, "more on the same", answers="R1")
    assert obs["undeliverable_disposal"] is True and "filed" not in obs
    assert obs["unrouted"] == ["R1"]
    assert list(fleet.rows()) == ["R1"] and fleet.status("R1") == ["open"]


def test_a_third_routine_cannot_settle_somebody_elses_row(fleet):
    fleet.report(TRIAGE, target=MENDER)
    fleet.read_inbox(MENDER)
    obs = fleet.report(FINDER, "I will take this", target=TRIAGE, answers="R1")
    assert obs["undeliverable_disposal"] is True
    assert obs["elsewhere"] == [("R1", MENDER)]
    assert fleet.status("R1") == ["in_progress"]


def test_the_two_refusals_name_different_moves(fleet):
    """A row delivered elsewhere is its owner's to answer; one nobody has was not routed yet."""
    fleet.report(TRIAGE, target=MENDER)
    fleet.report(FINDER)
    told = format_observation(fleet.report(FINDER, target=TRIAGE, settles=["R1", "R2"]))
    assert "REFUSED" in told and "Nothing was filed" in told
    assert f"R1 → {MENDER}" in told and "NOT ROUTED YET" in told and "R2" in told
    assert "supersedes" in told


def test_triage_settles_what_was_addressed_to_nobody(fleet):
    """An unaddressed report was given to triage. Its own may neither be settled as unrouted nor
    be routed to itself, so refused here it would never close."""
    fleet.report(TRIAGE, "about triage's own tooling")
    assert fleet.report(TRIAGE, "fixed", answers="R1", closes=True)["filed"]
    assert fleet.status("R1") == ["settled"]


def test_every_kind_of_open_row_has_somebody_who_can_close_it(fleet):
    """One without could never leave the ledger."""
    fleet.report(FINDER)
    fleet.report(TRIAGE)
    fleet.report(FINDER, target=MENDER)
    fleet.report(FINDER)
    fleet.report(TRIAGE, target=MENDER, supersedes=["R4"])
    rows = list(fleet.rows().values())
    stuck = [row["id"] for row in rows if not any(
        disposable(rows, [row["id"]], replier=slug)[0] for slug in (TRIAGE, MENDER, FINDER))]
    assert len(rows) == 5 and stuck == []


def test_a_folded_row_belongs_to_whoever_was_given_its_carrier(fleet):
    """To the end of the chain, or handing rows over and then answering as their owner would be
    refused."""
    fleet.report(FINDER)
    fleet.report(TRIAGE, target=MENDER, supersedes=["R1"])
    fleet.report(TRIAGE, target=MENDER, supersedes=["R2"])
    rows = list(fleet.rows().values())
    assert [owner_of(rows, i) for i in ("R1", "R3", "R404")] == [MENDER, MENDER, None]
    fleet.read_inbox(MENDER)
    assert fleet.report(MENDER, target=TRIAGE, settles=["R1", "R3"], closes=True)["filed"]


def test_ids_are_split_in_the_callers_order_and_named_once():
    rows = [{"id": "R1", "routine": "a", "target": "b"}, {"id": "R2", "routine": "a"},
            {"id": "R3", "routine": "c", "target": "a"}]
    assert disposable(rows, ["R3", "r1", " R1 ", "R2", "R404"], replier="a") == (
        ["R3"], ["R1"], ["R2", "R404"])
    assert disposable(rows, ["R2", "R404"], replier=TRIAGE) == (["R2"], [], ["R404"])


def test_a_row_already_settled_by_its_sender_stays_settled(fleet):
    """The rule holds at the write. Applied to history, it would reopen rows long done with."""
    fleet.report(FINDER)
    seed_reports(fleet.home, [{"id": "R2", "ts": "2026-09-01T00:00:00+02:00", "routine": FINDER,
                               "run_id": f"{FINDER}:20260901-000000", "title": "a follow-up",
                               "detail": "", "answers": "R1"}])
    assert fleet.status("R1") == ["settled"]
    assert owner_of(list(fleet.rows().values()), "R1") == ""
