"""One thread per problem and owner: a report takes older rows over, and past a few open threads to
one owner the next is refused."""

from __future__ import annotations

import pytest

from report_fleet import FINDER, MENDER, TRIAGE, ReportFleet
from rsched.engine.observations.render import format_observation
from rsched.messages.reports.ledger import file_report, retract_report
from rsched.messages.reports.threads import (
    OPEN_THREAD_CAP,
    ThreadCapError,
    open_threads,
    supersedable,
)


@pytest.fixture
def fleet(tmp_path):
    return ReportFleet(tmp_path)


def test_a_row_taken_over_follows_the_thread_it_joined(fleet):
    """It leaves triage as its carrier's owner's, and reads that carrier's state from then on, to
    the end of the chain when the carrier is itself taken over."""
    fleet.report(FINDER, "web-request clobbers --out")
    assert fleet.report(TRIAGE, target=MENDER, supersedes=["R1"])["supersedes"] == ["R1"]
    fold = fleet.rows()["R1"]["superseded"]
    assert (fold["by"], fold["to"]) == ("R2", MENDER)
    items = fleet.items()
    assert (items["R1"]["superseded"]["by"], items["R1"]["to"]) == ("R2", MENDER)
    assert items["R2"]["supersedes"] == ["R1"]
    fleet.report(TRIAGE, target=MENDER, supersedes=["R2"])
    assert fleet.status("R1", "R2", "R3") == ["open"] * 3
    fleet.read_inbox(MENDER)
    assert fleet.status("R1", "R2", "R3") == ["in_progress"] * 3
    fleet.report(MENDER, target=TRIAGE, answers="R3", closes=True)
    assert fleet.status("R1", "R2", "R3") == ["settled"] * 3


def test_a_row_belongs_to_the_first_thread_that_took_it(fleet):
    fleet.report(FINDER)
    fleet.report(TRIAGE, target=MENDER, supersedes=["R1"])
    obs = fleet.report(TRIAGE, target=MENDER, supersedes=["R1"])
    assert obs["unusable"] == [("R1", "is folded into R2 — the live row; name that instead")]
    assert fleet.rows()["R1"]["superseded"]["by"] == "R2"


def test_one_row_that_cannot_be_taken_over_refuses_the_whole_report(fleet):
    """Told that three of five were taken, a run would have to work out which two it still has."""
    fleet.report(FINDER)
    obs = fleet.report(TRIAGE, target=MENDER, supersedes=["R1", "R99"])
    assert obs["unusable"] == [("R99", "is unknown to the ledger")] and "filed" not in obs
    told = format_observation(obs)
    assert "REFUSED" in told and "R99 is unknown to the ledger" in told
    assert list(fleet.rows()) == ["R1"] and "superseded" not in fleet.rows()["R1"]


def test_each_row_that_cannot_be_taken_over_says_why():
    """Three causes, three moves. A folded one names the live row at the end of its chain, never
    one in the middle that nobody is working on. Each id is split once, in the caller's order: a
    repeated one would be folded twice."""
    rows = [{"id": "R1", "superseded": {"by": "R2"}}, {"id": "R2", "superseded": {"by": "R3"}},
            {"id": "R3"}, {"id": "R4", "retracted": {"ts": "x"}}, {"id": "R5"}]
    taken, refused = supersedable(rows, ["r1", "R5", "R404", "R4", "R3", " R5", "r404"])
    assert taken == ["R5", "R3"]
    assert refused == [("R1", "is folded into R3 — the live row; name that instead"),
                       ("R404", "is unknown to the ledger"), ("R4", "was retracted")]
    told = format_observation({"kind": "report", "unusable": refused})
    assert all(f"{rid} {why}" in told for rid, why in refused) and "R2" not in told


def test_a_retracted_row_cannot_be_taken_over(fleet):
    fleet.report(TRIAGE, target=MENDER)
    retract_report(fleet.home, "R1")
    obs = fleet.report(TRIAGE, target=MENDER, supersedes=["R1"])
    assert obs["unusable"] == [("R1", "was retracted")]


def test_an_archived_refusal_holding_bare_ids_still_renders():
    """A replayed run shows the refusal it had, not a line saying it could not be rendered."""
    told = format_observation({"kind": "report", "unusable": ["R2072"], "target": "digest"})
    assert "R2072 cannot be taken over" in told and "Nothing was filed" in told


# ---- the cap ---------------------------------------------------------------------------------

@pytest.fixture
def full(fleet):
    """Triage has as many threads open to the mender as one sender may."""
    for _ in range(OPEN_THREAD_CAP):
        fleet.report(TRIAGE, target=MENDER)
    return fleet


def test_the_next_parallel_thread_is_refused_and_told_what_to_fold_into(full):
    """Oldest first, that being the one to take over. Doing so frees the queue."""
    obs = full.report(TRIAGE, target=MENDER)
    assert (obs["thread_cap"], obs["oldest"]) == (OPEN_THREAD_CAP, "R1")
    assert obs["open_to_target"] == ["R1", "R2", "R3"]
    told = format_observation(obs)
    assert "REFUSED" in told and "R1, R2, R3" in told and "supersedes" in told
    assert len(full.rows()) == OPEN_THREAD_CAP
    obs = full.report(TRIAGE, target=MENDER, supersedes=["R1", "R2", "R3"])
    assert obs["filed"] and obs["supersedes"] == ["R1", "R2", "R3"]
    assert full.report(TRIAGE, "a new problem", target=MENDER)["filed"]


@pytest.mark.parametrize(("sender", "action"), [
    (TRIAGE, {"target": FINDER}), (FINDER, {"target": MENDER}), (TRIAGE, {})],
    ids=["another owner", "another sender", "triage"])
def test_the_cap_is_one_senders_threads_to_one_owner(full, sender, action):
    """A run that cannot name an owner must still be able to say what it found."""
    assert full.report(sender, **action).get("filed")


@pytest.mark.parametrize("disposal", [
    {"answers": "R4"}, {"settles": ["R4"], "closes": True}])
def test_a_reply_is_never_capped(full, disposal):
    """It reduces the count, and capping the way out is how a finding gets lost."""
    full.report(MENDER, target=TRIAGE)
    assert full.report(TRIAGE, target=MENDER, **disposal)["filed"]
    assert full.status("R4") == ["settled"]


def test_a_fold_that_took_nothing_over_is_one_more_thread(full):
    """What was asked for earns nothing: another filing can take the row between the check and the
    ledger's lock."""
    full.report(FINDER)
    full.report(FINDER, target=MENDER, supersedes=["R4"])
    with pytest.raises(ThreadCapError) as refused:
        file_report(full.home, routine=TRIAGE, run_id=f"{TRIAGE}:1", title="late",
                    target=MENDER, target_dir=full.home / MENDER, supersedes=("R4",))
    assert refused.value.open_ids == ["R1", "R2", "R3"] and len(full.rows()) == 5


def test_every_way_a_thread_ends_leaves_the_count():
    """An answer is itself open until somebody ends the exchange."""
    ends = {"routine": "a", "target": "b"}
    rows = [{"id": "R1", **ends},
            {"id": "R2", **ends, "retracted": {"ts": "x"}},
            {"id": "R3", **ends, "superseded": {"by": "R9"}},
            {"id": "R4", **ends, "answers": "R0", "closes": True},
            {"id": "R5", **ends}, {"id": "R6", **ends, "answers": "R5"},
            {"id": "R7", **ends, "target": "c"}, {"id": "R8", **ends, "routine": "c"}]
    assert open_threads(rows, routine="a", target="b") == ["R1", "R6"]
