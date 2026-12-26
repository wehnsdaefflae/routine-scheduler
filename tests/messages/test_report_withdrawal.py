"""Taking a report back before its owner has read it, and clearing one that was never delivered."""

from __future__ import annotations

import shutil

import pytest

from helpers import seed_reports
from report_fleet import MENDER, TRIAGE, ReportFleet
from rsched.messages.reports.ledger import discard_undelivered_report, retract_report
from rsched.readmodels.items.lost_work import undelivered


@pytest.fixture
def fleet(tmp_path):
    return ReportFleet(tmp_path)


def test_a_report_taken_back_is_never_delivered(fleet):
    """The row stays, with an event saying what became of it: the ledger only grows."""
    fleet.report(TRIAGE, "t", target=MENDER)
    assert retract_report(fleet.home, "R1")["title"] == "t"
    assert fleet.read_inbox(MENDER) == []
    assert fleet.rows()["R1"]["retracted"]["ts"]
    assert fleet.status("R1") == ["dropped"]
    with pytest.raises(ValueError, match="already retracted"):
        retract_report(fleet.home, "R1")


def test_only_a_report_still_waiting_can_be_taken_back(fleet):
    """One in its owner's hands is work under way, stamped as read or not: between the two the
    message is already gone. A target that no longer exists can read nothing, so there the missing
    message proves no such thing."""
    with pytest.raises(LookupError):
        retract_report(fleet.home, "R99")
    fleet.report(TRIAGE)                                   # R1: triage reads it, nobody else
    with pytest.raises(ValueError, match="unaddressed"):
        retract_report(fleet.home, "R1")
    fleet.report(TRIAGE, target=MENDER)                    # R2: read
    fleet.read_inbox(MENDER)
    fleet.report(TRIAGE, target=MENDER)                    # R3: taken, not yet stamped
    (fleet.home / MENDER / "inbox" / "msg-rep-R3.json").unlink()
    for report_id in ("R2", "R3"):
        with pytest.raises(ValueError, match="picked up"):
            retract_report(fleet.home, report_id)
    fleet.report(TRIAGE, target=MENDER)                    # R4: its reader is gone
    shutil.rmtree(fleet.home / MENDER)
    retract_report(fleet.home, "R4")
    assert [bool(row.get("retracted")) for row in fleet.rows().values()] == [
        False, False, False, True]


def test_a_reply_taken_back_settles_nothing(fleet):
    """The answer never arrived, so the exchange is open again."""
    fleet.report(TRIAGE, target=MENDER)
    fleet.read_inbox(MENDER)
    fleet.report(MENDER, target=TRIAGE, answers="R1")
    assert fleet.status("R1") == ["settled"]
    retract_report(fleet.home, "R2")
    assert fleet.status("R1", "R2") == ["in_progress", "dropped"]


def test_a_report_nobody_was_ever_sent_can_be_discarded(fleet):
    """An addressed row appended by hand has no message, so no run can drain it and the page would
    call it lost for ever. One whose message waits is taken back instead."""
    seed_reports(fleet.home, [{"id": "R1", "ts": "2026-09-04T10:00:00+02:00",
                               "routine": "operator", "target": MENDER, "title": "by hand"}])
    lost = [row["id"] for row in undelivered(list(fleet.rows().values()), fleet.home)]
    assert lost == ["R1"]
    assert discard_undelivered_report(fleet.home, "R1")["id"] == "R1"
    assert fleet.status("R1") == ["dropped"]
    assert undelivered(list(fleet.rows().values()), fleet.home) == []
    fleet.report(TRIAGE, target=MENDER)
    with pytest.raises(ValueError, match="still waiting"):
        discard_undelivered_report(fleet.home, "R2")
    with pytest.raises(LookupError):
        discard_undelivered_report(fleet.home, "R404")
