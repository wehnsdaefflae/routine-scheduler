"""The one name each part of the job layer has on disk (`job:` on a check, `jobs:` in the
capabilities, `state/jobs.json` and its `jobs` list): any other name is refused or not read."""

from __future__ import annotations

import json

import pytest

from rsched.fleet import jobs
from rsched.permissions.capabilities import effective_settings, normalize_capabilities
from rsched.scheduling.gates.checks import validate as validate_checks


def test_a_check_names_its_job_under_job():
    """`task:` is an unknown key the gate validation names, and a check carrying it watches
    no job."""
    checks = [{"id": "c1", "kind": "mail", "task": "alpha", "host": "h", "user_secret": "U",
               "password_secret": "P"},
              {"id": "c2", "kind": "mail", "job": "beta", "host": "h", "user_secret": "U",
               "password_secret": "P"}]
    assert jobs.checks_by_job(checks) == {"beta": ["c2"]}
    assert validate_checks(checks[1:]) == []
    assert any("task" in p for p in validate_checks(checks[:1]))


def test_the_capability_is_jobs_and_another_name_is_an_unknown_key():
    """A config naming `tasks:` is told so, rather than opening the layer under a name
    nothing writes."""
    for raw in ({"tasks": "on"}, {"tasks": True}):
        caps, problems = normalize_capabilities(raw)
        assert caps == {}, raw
        assert any("capabilities.tasks: unknown key" in p for p in problems), raw
        assert effective_settings(caps)["jobs"] == "off", raw


@pytest.mark.parametrize(("filename", "key"), [("tasks.json", "tasks"), ("jobs.json", "tasks")],
                         ids=["another file", "another list key"])
def test_a_store_under_another_name_is_not_read_and_not_touched(tmp_path, filename, key):
    """Such a file is the routine's own data: it opens no job, reports no problem, and is never
    deleted."""
    path = tmp_path / "state" / filename
    path.parent.mkdir()
    path.write_text(json.dumps(
        {"version": 1, key: [{"id": "fieldsurvey", "title": "FieldSurvey", "brief": "b",
                              "state": "active", "workspace": "tasks/fieldsurvey"}],
         "deleted": [], "run": {}}), encoding="utf-8")
    assert jobs.store_path(tmp_path).name == "jobs.json"
    assert jobs.load(tmp_path)["jobs"] == []
    assert jobs.problems(tmp_path) == []
    assert path.is_file()


def test_a_job_with_no_workspace_of_its_own_works_under_jobs():
    assert jobs.workspace_rel({"id": "fresh"}) == "jobs/fresh"
