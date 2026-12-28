"""A routine's jobs: which of them a run is due to work on, what a checkpoint or an unfinished run
leaves behind, where a job may keep its files, and the setting that switches the layer on.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from rsched.engine.actions.schema.jobfields import JOB_VERBS
from rsched.engine.jobs import ops
from rsched.fleet import jobs
from rsched.permissions.capabilities import effective_settings, normalize_capabilities

TZ = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 10, 7, 9, 0, tzinfo=TZ)
TODAY = NOW.date()
CHECKS = [{"id": "a-mail", "kind": "mail", "job": "a"},
          {"id": "b-page", "kind": "url_changed", "job": "b"},
          {"id": "routine-wide", "kind": "url_changed"}]


def _job(tid, **kw):
    return {"id": tid, "title": tid.upper(), "brief": "b", "state": "active", **kw}


def _doc(*ts):
    return {"version": 1, "jobs": list(ts), "deleted": [], "run": {}}


def _gate(*working):
    return {"decision": "run", "reason": "x",
            "checks": [{"id": c["id"], "kind": c["kind"], "work": c["id"] in working,
                        "reason": "found something" if c["id"] in working else "nothing"}
                       for c in CHECKS]}


def _due(doc, gate):
    due, resting = jobs.due_for_run(doc, gate=gate, checks=CHECKS, today=TODAY, now=NOW)
    return [d["id"] for d in due], [r["id"] for r in resting]


def test_a_tagged_check_that_found_work_makes_only_its_job_due():
    due, resting = _due(_doc(_job("a"), _job("b")), _gate("a-mail"))
    assert (due, resting) == (["a"], ["b"])


def test_an_untagged_check_that_found_work_makes_every_job_due():
    due, _ = _due(_doc(_job("a"), _job("b")), _gate("routine-wide"))
    assert due == ["a", "b"]


@pytest.mark.parametrize("gate", [None, {"decision": "bypass", "reason": "scope"},
                                  {"decision": "run", "reason": "pending inbox"}])
def test_a_fire_whose_checks_were_not_asked_makes_every_job_due(gate):
    """Fail-open: nothing measured which jobs are quiet, so none may be skipped."""
    due, resting = _due(_doc(_job("a"), _job("b")), gate)
    assert (due, resting) == (["a", "b"], [])


def test_paused_and_done_jobs_are_never_due():
    due, resting = _due(_doc(_job("a", state="paused"), _job("b", state="done")), None)
    assert (due, resting) == ([], [])


def test_a_job_no_check_watches_is_due_unless_it_rests_until_a_wake_date():
    doc = _doc(_job("c"), _job("d", wake=(TODAY + timedelta(days=3)).isoformat()),
               _job("e", wake=TODAY.isoformat()))
    due, resting = _due(doc, _gate())
    assert due == ["c", "e"] and resting == ["d"]


def test_carry_and_the_quiet_limit_make_a_watched_job_due_by_its_clock():
    stale = (NOW - timedelta(days=8)).isoformat()
    fresh = (NOW - timedelta(days=2)).isoformat()
    doc = _doc(_job("a", carry="deferred by r1: waits"),
               _job("b", quiet_days=7, last={"at": stale}))
    due, _ = _due(doc, _gate())
    assert due == ["a", "b"]
    doc = _doc(_job("a"), _job("b", quiet_days=7, last={"at": fresh}))
    assert _due(doc, _gate()) == ([], ["a", "b"])


def test_a_quiet_limit_lets_a_job_no_check_watches_rest():
    """The limit is the job's own clock: inside it the job rests, past it — or never processed —
    it is due, whether or not a gate check watches it."""
    def one(**over):
        return _due(_doc(_job("c", quiet_days=7, **over)), _gate())
    assert one(last={"at": (NOW - timedelta(days=2)).isoformat()}) == ([], ["c"])
    assert one(last={"at": (NOW - timedelta(days=8)).isoformat()}) == (["c"], [])
    assert one() == (["c"], [])


def test_clock_due_is_what_admits_a_fire(tmp_path):
    (tmp_path / "state").mkdir()
    jobs.save(tmp_path, _doc(_job("a", carry="left over"), _job("b")))
    assert jobs.clock_due(tmp_path, CHECKS, today=TODAY, now=NOW) == [
        ("a", "carried over: left over")]


def test_a_deferred_checkpoint_carries_the_job_and_any_other_settles_it():
    job = _job("a", carry="old", wake=TODAY.isoformat())
    jobs.record_checkpoint(job, run_id="r:1", outcome="deferred", summary="later", today=TODAY)
    assert job["carry"].startswith("deferred by r:1") and job["last"]["outcome"] == "deferred"
    assert "wake" not in job          # a wake date that has come is spent by processing
    jobs.record_checkpoint(job, run_id="r:2", outcome="advanced", summary="done",
                            wake="2026-10-20", today=TODAY)
    assert "carry" not in job and job["wake"] == "2026-10-20"
    assert [h["run"] for h in job["history"]] == ["r:2", "r:1"]


def test_carry_unprocessed_marks_what_the_run_owed_and_never_checkpointed(tmp_path):
    (tmp_path / "state").mkdir()
    doc = _doc(_job("a"), _job("b"), _job("c", state="paused"))
    doc["run"] = {"run_id": "r:1", "due": [{"id": "a"}, {"id": "b"}, {"id": "c"}],
                  "done": {"a": "advanced"}, "open": "b"}
    jobs.save(tmp_path, doc)
    assert jobs.carry_unprocessed(tmp_path, "r:1", "ended (partial)") == ["b"]
    back = jobs.load(tmp_path)
    assert jobs.find(back, "b")["carry"] == "run r:1 ended (partial) before checkpointing it"
    assert back["run"]["open"] == "" and back["run"]["ended"]
    assert jobs.carry_unprocessed(tmp_path, "r:other", "x") == []   # not this run's ledger


def test_store_problems_name_a_broken_file(tmp_path):
    jobs.save(tmp_path, jobs.empty())
    jobs.store_path(tmp_path).write_text('{"jobs": [{"id": "A B"}, {"id": "x", '
                                         '"state": "gone"}]}')
    assert jobs.problems(tmp_path) == ["jobs.json: job #1 has no kebab-case id",
                                        "jobs.json: job 'x' has state 'gone'"]


@pytest.mark.parametrize(("rel", "ok"), [("jobs/x", True), ("work/x", True),
                                         ("state/x", False), ("../x", False), ("/abs", False),
                                         (".memory", False), (".jobs/x", False), (".doc_cache/x", False)])
def test_a_workspace_stays_inside_the_routine_and_off_its_own_places(rel, ok):
    assert (jobs.workspace_problem(rel) == "") is ok


@pytest.mark.parametrize(("raw", "want"), [("on", "on"), ("off", "off"), (True, "on"),
                                           (False, "off")])
def test_the_jobs_setting_reads_on_or_off_whatever_yaml_made_of_it(raw, want):
    caps, problems = normalize_capabilities({"jobs": raw})
    assert problems == [] and effective_settings(caps)["jobs"] == want


def test_a_bad_jobs_value_is_reported_with_the_value_and_reads_off():
    """The refusal names what it GOT: the one fact that identifies the mistake."""
    caps, problems = normalize_capabilities({"jobs": "sometimes"})
    assert problems == ["capabilities.jobs must be off or on, not 'sometimes'"]
    assert effective_settings(caps)["jobs"] == "off"


def test_a_permission_doc_cannot_require_the_job_layer():
    _caps, problems = normalize_capabilities({"jobs": "on"}, label="requires", requires=True)
    assert problems and "setting the user chooses" in problems[0]


def test_parse_day_reads_a_date_or_nothing():
    assert jobs.parse_day("2026-10-20T08:00") == date(2026, 10, 20)
    assert jobs.parse_day("soon") is None


def test_every_verb_the_action_accepts_has_its_handler():
    """The validator lets a verb through to a table lookup, so a verb without one is a crash."""
    assert tuple(ops._VERBS) == JOB_VERBS
