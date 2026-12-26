"""Where a report goes: to triage, or into the inbox of a routine that will read it on its next
scheduled run. It starts no run, and one nobody would read is refused while its sender can still
redirect it."""

from __future__ import annotations

import pytest

from report_fleet import FINDER, MENDER, TRIAGE, ReportFleet
from rsched.core.paths import atomic_write_json
from rsched.engine.observations.render import format_observation
from rsched.fleet import jobs
from rsched.messages import inbox
from rsched.messages.reports.ledger import reports_path, stamp_delivered


@pytest.fixture
def fleet(tmp_path):
    return ReportFleet(tmp_path)


def _files(root) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def test_an_unaddressed_report_waits_in_triage(fleet):
    """It is delivered to nobody, and the page shows it as open work without an owner."""
    fleet.report(FINDER, "something is wrong and I cannot say whose")
    assert "target" not in fleet.rows()["R1"]
    item = fleet.items()["R1"]
    assert (item["to"], item["delivered"], item["status"]) == ("", {}, "open")
    assert not list(fleet.home.glob("*/inbox"))


def test_an_addressed_report_waits_in_its_owners_inbox_and_starts_no_run(fleet):
    """One file, and nothing else: no one-shot, no state, no run. The owner's next scheduled run
    drains it."""
    obs = fleet.report(TRIAGE, "stages contradict main.md", target=MENDER, detail="l.12, l.8")
    assert (obs["filed"], obs["id"], obs["target"]) == (True, "R1", MENDER)
    assert fleet.rows()["R1"]["target"] == MENDER
    assert _files(fleet.home / MENDER) == ["inbox/msg-rep-R1.json", "routine.yaml"]
    assert {p.split("/")[0] for p in _files(fleet.home)} == {".control", TRIAGE, MENDER, FINDER}
    assert not (fleet.home / ".control" / "schedule-once").exists()


def test_the_run_that_reads_it_is_recorded_on_the_row(fleet):
    """Its sender is named, which keeps it apart from what a person wrote."""
    fleet.report(TRIAGE, "stages contradict main.md", target=MENDER)
    assert "delivered" not in fleet.rows()["R1"]
    (message,) = fleet.read_inbox(MENDER)
    assert (message["via"], message["report"], message["from"]) == ("report", "R1", TRIAGE)
    assert f"REPORT R1 from routine `{TRIAGE}`" in message["text"]
    assert fleet.rows()["R1"]["delivered"]["run_id"] == f"{MENDER}:20260915-130000"


def test_a_message_that_is_no_report_leaves_the_ledger_alone(tmp_path):
    inbox.file_message(tmp_path / "r", "hi", via="web")
    (message,) = inbox.drain_messages(tmp_path / "r", tmp_path / "consumed")
    assert "report" not in message and "from" not in message
    assert stamp_delivered(tmp_path, [message], run_id="r:1") == []
    assert not reports_path(tmp_path).exists()


# ---- nobody would read it --------------------------------------------------------------------

OFF = "slug: off\nenabled: false\n"


def test_a_run_cannot_report_to_itself(fleet):
    assert fleet.report(TRIAGE, target=TRIAGE)["self_target"] is True
    assert fleet.rows() == {}


def test_a_misspelt_target_is_offered_the_routines_that_read(fleet):
    """Nothing is filed: a row addressed to nobody could never be delivered. One that is switched
    off is no suggestion, however close its name."""
    fleet.add("config-optimiser", OFF)
    fleet.add("config-optimizer-two")
    obs = fleet.report(TRIAGE, target="config-optimizr")
    assert obs["unknown_target"] is True and "filed" not in obs
    assert "config-optimizer-two" in obs["suggestions"]
    assert obs["valid_targets"] == sorted(["config-optimizer-two", FINDER, MENDER, TRIAGE])
    assert fleet.rows() == {} and not list(fleet.home.glob("*/inbox"))


def test_a_report_to_a_switched_off_routine_is_refused_with_when_it_last_ran(fleet):
    """It starts no run, so it would collect rows for ever and read none. Both moves that work are
    named: the routine that owns the problem now, or triage."""
    off = fleet.add("off", OFF)
    atomic_write_json(off / "runs" / "20261001-030000" / "status.json", {
        "run_id": "off:20261001-030000", "state": "finished", "turn": 9,
        "updated": "2026-10-01T03:20:00+02:00"})
    obs = fleet.report(TRIAGE, target="off")
    assert obs["target_unreachable"] is True and obs["state"] == "disabled"
    assert (obs["last_run"], obs["last_run_state"]) == ("20261001-030000", "finished")
    text = format_observation(obs)
    assert "is disabled" in text and "20261001-030000" in text
    assert "leave `target` out entirely to send it to triage" in text
    assert fleet.rows() == {} and not (off / "inbox").exists()


def test_a_routine_done_for_good_is_told_apart_from_a_paused_one(fleet):
    """A reached finish line is permanent, where a switch may be a pause. It is derived, never
    written: the routine still says it is enabled."""
    done = fleet.add("done")
    atomic_write_json(done / "state" / "finish-line.json", {"outcomes": [], "until": "2026-08-20"})
    obs = fleet.report(TRIAGE, target="done")
    assert obs["target_unreachable"] is True and obs["state"] == "retired"
    assert "finish line" in obs["because"]
    assert obs["last_run_state"] == "it has never run"


def test_the_refusal_names_the_routine_that_took_the_work_over(fleet):
    """The usual reason a routine is off is that its work moved. The one carrying it as a job comes
    first, with the job to name; the sender, which shares the tag, may not report to itself."""
    fleet.add("fieldsurvey", OFF + "tags: [edu]\n")
    fleet.add(TRIAGE, "slug: self-audit\ntags: [edu]\n")
    job = jobs.new_job("fieldsurvey", "FieldSurvey", "", by="operator")
    jobs.save(fleet.add("edu", "slug: edu\ntags: [edu]\n"),
              {**jobs.empty(), "jobs": [{**job, "origin": "fieldsurvey"}]})
    obs = fleet.report(TRIAGE, target="fieldsurvey")
    assert obs["suggestions"][0] == {"slug": "edu", "job": "fieldsurvey",
                                     "why": "carries 'fieldsurvey' as its job 'fieldsurvey'"}
    assert TRIAGE not in [s["slug"] for s in obs["suggestions"]]
    text = format_observation(obs)
    assert "Routines that would read it: 'edu'" in text
    assert "name the job 'fieldsurvey' in the title" in text


@pytest.mark.parametrize("config", ["slug: fine\n", ": : not yaml : :\n"])
def test_a_routine_that_is_on_or_unreadable_takes_reports(fleet, config):
    """A config that cannot be read stands in as a disabled one, and refusing on that would refuse
    the one report that can get it fixed."""
    target = fleet.add("target", config)
    obs = fleet.report(TRIAGE, "its routine.yaml no longer parses", target="target")
    assert obs["filed"] is True and "target_unreachable" not in obs
    assert (target / "inbox" / "msg-rep-R1.json").is_file()
