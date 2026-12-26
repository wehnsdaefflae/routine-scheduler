"""A `closes` that names nothing to close is dropped and the run told so. The notice still arrives,
owes no reply and settles no row; refusing it would cost the run a turn, and dropping it in silence
would leave its sender believing a thread had ended."""

from __future__ import annotations

import pytest

from report_fleet import MENDER, TRIAGE, ReportFleet
from rsched.engine.actions.schema.kindprose import kind_bullets
from rsched.engine.actions.validate import validate_action
from rsched.engine.observations.render import format_observation
from rsched.messages.reports.disposal import Disposal
from rsched.messages.reports.ledger import file_report
from rsched.scheduling.gates.builtin import pending_inbox


@pytest.fixture
def fleet(tmp_path):
    return ReportFleet(tmp_path)


@pytest.mark.parametrize(("named", "stands"), [
    ({}, False), ({"answers": "R1"}, True), ({"settles": ("R1",)}, True)])
def test_a_closure_stands_only_beside_something_it_disposes_of(named, stands):
    disposal = Disposal(closes=True, **named)
    assert (disposal.closes, disposal.closes_dropped) == (stands, not stands)


@pytest.mark.parametrize("fields", [{}, {"target": "scheduler-builder"}, {"answers": "R3"}])
def test_the_grammar_accepts_it_with_or_without_one(fields):
    assert validate_action({"say": "s", "kind": "report", "title": "fixed, no reply needed",
                            "closes": True, **fields}) == []


def test_the_notice_is_delivered_owing_nothing_and_settling_nothing(fleet):
    obs = fleet.report(TRIAGE, "fixed, no reply needed", target=MENDER, closes=True)
    assert (obs["filed"], obs["closes_dropped"]) == (True, True)
    assert not {"closes", "settles", "answers"} & set(fleet.rows()["R1"])
    (message,) = fleet.read_inbox(MENDER)
    assert message["no_reply"] is True and "closes" not in message
    assert message["text"].splitlines()[0] == (
        f"REPORT R1 from routine `{TRIAGE}` (no reply needed — settles no row)")
    assert fleet.loop(MENDER).ctx.reports_open == []


def test_a_caller_that_builds_the_disposal_itself_is_corrected_too(fleet):
    """Taking rows over is no disposal: it hands them on. The value is corrected where it is made,
    so no caller files a closure the grammar never saw."""
    fleet.report(TRIAGE)
    assert file_report(fleet.home, routine="x", run_id="x:1", title="folding", target=MENDER,
                       target_dir=fleet.home / MENDER, supersedes=("R1",),
                       disposal=Disposal(closes=True)) is not None
    assert not {"closes", "settles"} & set(fleet.rows()["R2"])


def test_the_corrected_notice_buys_a_run_and_a_closure_does_not(fleet):
    """Nobody has read the notice. Marked as the closure it asked to be, it would be hidden from
    its reader."""
    fleet.report(TRIAGE, target=MENDER, closes=True)
    assert pending_inbox(fleet.home / MENDER) is True
    fleet.report(TRIAGE, target=MENDER)
    fleet.read_inbox(MENDER)
    fleet.report(MENDER, "done", target=TRIAGE, answers="R2", closes=True)
    assert pending_inbox(fleet.home / TRIAGE) is False


def test_the_run_is_told_what_was_dropped_and_what_to_name_instead(fleet):
    told = format_observation(fleet.report(TRIAGE, target=MENDER, closes=True))
    assert "report filed as R1" in told and "Your `closes` was DROPPED" in told
    assert "it settled no row" in told and "Name the row in `answers` or `settles`" in told
    assert "DROPPED" not in format_observation(fleet.report(TRIAGE, target=MENDER))


def test_the_prompt_teaches_the_drop():
    """A bullet that promised a refusal would teach runs a rule the grammar does not have."""
    bullet = kind_bullets({"report"}, util_confirm="", ask_timeout_min=480)
    assert "alone it is DROPPED" in bullet
    assert "refused" not in bullet.split("Past a few open threads")[0]
