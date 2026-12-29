"""A report to a routine that reads its inbox but starts no run of its own is filed WITH a notice —
not a refusal, because a manual routine does read its inbox on the run a person starts, but "it
reads this on its next scheduled run" names no time for it and the sender is the only one holding
the context to choose triage instead; the measured case is R4209, undelivered for 11 days in a
routine last run 26 days before."""

from __future__ import annotations

import pytest

from report_fleet import MENDER, TRIAGE, ReportFleet
from rsched.core.paths import atomic_write_json
from rsched.engine.observations.render import format_observation
from rsched.fleet import lanes
from rsched.scheduling import schedule_once

CRONNED = "slug: cronned\nschedule:\n  cron: '0 3 * * *'\n"


@pytest.fixture
def fleet(tmp_path):
    return ReportFleet(tmp_path)


def test_a_report_to_a_routine_nothing_starts_is_filed_and_says_so(fleet):
    """It is FILED — the routine reads its inbox when someone runs it — and the observation
    replaces the claim about a next scheduled run, which names no time for this target."""
    obs = fleet.report(TRIAGE, "the util is broken", target=MENDER)
    assert obs["filed"] is True and obs["starts_no_run"] is True
    assert obs["why"] == "it has no schedule, no lane and no trigger"
    assert obs["delivery"] == "the target reads it on the next run a person starts by hand"
    assert (fleet.home / MENDER / "inbox" / "msg-rep-R1.json").is_file()


def test_the_run_is_told_when_the_target_last_ran_and_what_to_do(fleet):
    """The age is the substance: a routine nobody has run for weeks reads nothing for weeks."""
    atomic_write_json(fleet.home / MENDER / "runs" / "20261125-030000" / "status.json",
                      {"run_id": f"{MENDER}:20261125-030000", "state": "finished", "turn": 4,
                       "updated": "2026-11-25T03:20:00+01:00"})
    told = format_observation(fleet.report(TRIAGE, "the util is broken", target=MENDER))
    assert "NOTHING STARTS A RUN of it" in told
    assert "it last ran 20261125-030000 (finished)" in told
    assert "file it again without `target` — triage is read" in told
    assert "reads this on its next scheduled run" not in told


def test_a_target_with_its_own_cron_gets_no_notice(fleet):
    """The ordinary case must stay ordinary: a scheduled routine really does read it next run."""
    fleet.add("cronned", CRONNED)
    obs = fleet.report(TRIAGE, "a finding", target="cronned")
    assert obs["filed"] is True and "starts_no_run" not in obs
    assert obs["delivery"] == "the target reads it on its next scheduled run"
    assert "NOTHING STARTS A RUN" not in format_observation(obs)


def test_a_member_of_a_scheduled_lane_gets_no_notice(fleet):
    """A lane's cron suppresses its members' own, so the lane IS the member's schedule."""
    lanes.create(fleet.home, name="Morning", members=[{"slug": MENDER}], cron="0 7 * * *")
    assert "starts_no_run" not in fleet.report(TRIAGE, "a finding", target=MENDER)


def test_a_member_of_a_paused_lane_is_told_the_lane_is_what_stopped(fleet):
    """A paused lane fires nothing, and the member's own cron is suppressed while it is in one:
    naming the lane is the difference between a one-click fix and a hunt."""
    lanes.create(fleet.home, name="Morning", members=[{"slug": MENDER}], cron="0 7 * * *")
    lane = lanes.list_lanes(fleet.home)[0]
    lanes.update(fleet.home, lane["id"], paused=True)
    obs = fleet.report(TRIAGE, "a finding", target=MENDER)
    assert obs["starts_no_run"] is True
    assert obs["why"] == "its lane “Morning” is paused"


def test_a_target_with_an_event_trigger_gets_no_notice(fleet):
    """A webhook can start it at any moment — no clock, but not nothing."""
    fleet.add("hooked",
              "slug: hooked\ntriggers:\n  - id: t-1\n    type: webhook\n    token: abc\n")
    assert "starts_no_run" not in fleet.report(TRIAGE, "a finding", target="hooked")


def test_a_target_with_an_armed_one_shot_gets_no_notice(fleet):
    """A one-shot is a run already booked: it reads its inbox then."""
    schedule_once.arm(fleet.home, MENDER,
                      fire_at=schedule_once.parse_fire_at("2027-01-05T09:00:00"),
                      reason="a look", requested_by="t:1")
    assert "starts_no_run" not in fleet.report(TRIAGE, "a finding", target=MENDER)


def test_a_switched_off_target_is_still_refused_not_merely_noticed(fleet):
    """The notice is for a routine that would read it. One that starts no run AT ALL is the
    older, stronger case and keeps its refusal: nothing is filed."""
    fleet.add("off", "slug: off\nenabled: false\n")
    obs = fleet.report(TRIAGE, "a finding", target="off")
    assert obs["target_unreachable"] is True
    assert "filed" not in obs and "starts_no_run" not in obs
