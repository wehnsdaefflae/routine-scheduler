"""The pre-D174 spellings of the job layer, none of which is read any more."""

from __future__ import annotations

import json

from rsched.core.actionkinds import KINDS
from rsched.core.schema_guard import validate
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.retiredkinds import hint
from rsched.engine.models.judge import diagnose
from rsched.fleet import jobs
from rsched.permissions.capabilities import effective_settings, normalize_capabilities
from rsched.scheduling.gates.checks import validate as validate_checks

# ── the run-gate check key ─────────────────────────────────────────────────────────────────

def test_a_check_names_its_job_under_job_and_the_pre_rename_key_is_refused():
    """Every installed config spells the key `job:`, so `task:` is an unknown key the gate
    validation names, and a check carrying it watches no job."""
    checks = [{"id": "c1", "kind": "mail", "task": "alpha", "host": "h", "user_secret": "U",
               "password_secret": "P"},
              {"id": "c2", "kind": "mail", "job": "beta", "host": "h", "user_secret": "U",
               "password_secret": "P"}]
    assert jobs.checks_by_job(checks) == {"beta": ["c2"]}
    assert validate_checks(checks[1:]) == []
    assert any("task" in p for p in validate_checks(checks[:1]))


# ── the other spellings that are not read ────────────────────────────────────────

def test_the_pre_rename_capabilities_key_is_not_read_and_reads_as_an_unknown_key():
    """The capability half of the deprecation is gone: every installed routine.yaml spells it
    `jobs:`, so a file still naming `tasks:` is told so rather than silently switching the
    layer on under a spelling nothing writes."""
    for raw in ({"tasks": "on"}, {"tasks": True}):
        caps, problems = normalize_capabilities(raw)
        assert caps == {}, raw
        assert any("capabilities.tasks: unknown key" in p for p in problems), raw
        assert effective_settings(caps)["jobs"] == "off", raw


def test_the_pre_rename_store_file_is_not_read(tmp_path):
    """The store half converged by itself — the first save after the rename wrote the canonical
    name — so the old file is the routine's own data and nothing reads it; it is never deleted
    either, and a store that is not read cannot report problems."""
    d = tmp_path / "fau"
    (d / "state").mkdir(parents=True)
    (d / "state" / "tasks.json").write_text(json.dumps(
        {"version": 1, "tasks": [{"id": "nanogeofeld", "title": "NanoGeofeld", "brief": "b",
                                  "state": "active", "workspace": "tasks/nanogeofeld"}],
         "deleted": [], "run": {}}), encoding="utf-8")
    assert jobs.store_path(d).name == "jobs.json"
    assert jobs.load(d)["jobs"] == []
    assert jobs.problems(d) == []
    assert (d / "state" / "tasks.json").is_file()


def test_the_pre_rename_list_key_inside_the_store_is_not_read(tmp_path):
    d = tmp_path / "fau"
    (d / "state").mkdir(parents=True)
    (d / "state" / "jobs.json").write_text(
        json.dumps({"version": 1, "tasks": [{"id": "nanogeofeld"}], "deleted": [], "run": {}}),
        encoding="utf-8")
    assert jobs.load(d)["jobs"] == []
    assert jobs.problems(d) == []


def test_a_default_workspace_for_a_new_job_is_the_new_name():
    assert jobs.workspace_rel({"id": "fresh"}) == "jobs/fresh"


# ── the action kind, which gets NO alias ──────────────────────────────────────────────────

def test_the_retired_kind_is_gone_from_the_schema():
    assert "task" not in KINDS and "job" in KINDS
    stale = {"say": "s", "kind": "task", "verb": "list"}
    assert validate(stale, ACTION_SCHEMA) != []


def test_the_retired_kind_gets_no_correction_because_nothing_spells_it():
    """D174's rename register pointed `task` at `job`. It was removed once a sweep of every
    recipe, library pattern and seed on disk found the kind spelled nowhere — the correction
    had never fired, and a shim nothing reaches is what the no-backwards-compatibility rule
    is about. The ACTION KIND is simply refused, with no promise of a resend.
    """
    stale = {"say": "s", "kind": "task", "verb": "checkpoint", "id": "nanogeofeld",
             "outcome": "advanced", "summary": "x"}
    assert validate(stale, ACTION_SCHEMA) != []
    assert hint(stale) == ""
    assert "job" not in diagnose(stale)


def test_an_ordinary_invalid_action_gets_no_retired_kind_hint():
    assert hint({"kind": "util", "name": "codemap"}) == ""
    assert hint({"kind": "job", "verb": "list"}) == ""
    assert hint({}) == ""
