"""The words a check is written in: one table, that the config, the console, the daemon and the
kit in its jail all judge by, and the verdict over a whole list of checks.
"""

from __future__ import annotations

import json

import pytest

from kit_context import kit_context, ok_since
from rsched.config.rungate import RunGateConfig
from rsched.scheduling.gates import checks as gate_checks
from rsched.scheduling.gates.kit import run as kit


def test_every_kind_the_table_names_is_accepted_by_the_config():
    """A gate the loader refuses that the console offered would be saved and never asked."""
    for kind, (_meaning, spec) in gate_checks.KINDS.items():
        example = {"kind": kind, **{n: {"list": ["x"], "int": 3, "bool": True}.get(t, "x")
                                    for n, (t, req, _h) in spec.items() if req}}
        if kind == "mail":
            example.update(user_secret="U", password_secret="P")
        if kind == "dates":
            example["from"] = "2026-01-01"
        if kind == "unpaired_files":
            example["output"] = "{stem}.out"
        if kind == "weekdays":
            example["days"] = [0]
        RunGateConfig(enabled=True, checks=[example])


def test_every_kind_but_the_script_has_its_answering_function():
    """The vocabulary and the jail-side table never import each other, so a kind can be named in
    one and missing from the other."""
    assert set(kit.CHECKS) == set(gate_checks.KINDS) - {"script"}


@pytest.mark.parametrize(("check", "says"), [
    ({"kind": "weekdays", "days": 3}, "days must be a list"),
    ({"kind": "weekdays", "days": True}, "weekdays.days are numbers"),
    ({"kind": ["mail"]}, "unknown kind"),
])
def test_a_wrongly_typed_check_is_a_problem_never_a_crash(check, says):
    """A person or a run wrote it: a wrong type is one more sentence in the answer, or it takes the
    config load or the fire down."""
    assert any(says in p for p in gate_checks.validate([check]))


def test_a_fail_policy_the_gate_does_not_have_is_refused():
    """Ignored in silence, a typo would leave the routine believing that a check fails closed."""
    good = [{"kind": "max_quiet", "days": 7, "on_unknown": "skip"}]
    assert gate_checks.validate(good) == []
    bad = [{"kind": "max_quiet", "days": 7, "on_unknown": "fail"}]
    assert any("on_unknown" in p for p in gate_checks.validate(bad))


def test_a_check_may_name_the_job_it_watches_but_never_for_the_routines_own_backstop():
    ok = [{"id": "m", "kind": "weekdays", "days": [0], "job": "fieldsurvey"}]
    assert gate_checks.validate(ok) == []
    assert gate_checks.validate([{"kind": "weekdays", "days": [0], "job": "Not A Slug"}]) == [
        "run_gate.checks[0]: job is the kebab-case id of the job this check watches"]
    assert "give the job quiet_days" in gate_checks.validate(
        [{"kind": "max_quiet", "days": 3, "job": "a"}])[0]


def test_the_vocabulary_endpoint_serves_the_kit(api_client):
    c, _ = api_client
    kinds = c.get("/api/gate/kinds").json()["kinds"]
    assert set(kinds) == set(gate_checks.KINDS)
    assert kinds["max_quiet"]["params"]["days"]["required"] is True


# ---- the verdict over a list -------------------------------------------------------------------


def test_one_working_check_is_enough_and_every_check_must_agree_to_skip(tmp_path):
    checks = [{"kind": "max_quiet", "days": 5}, {"kind": "state", "file": "state/q"}]
    assert kit.evaluate(kit_context(tmp_path, checks, last_ok=ok_since(1)))["decision"] == "skip"
    (tmp_path / "routine/state").mkdir(parents=True)
    (tmp_path / "routine/state/q").write_text("item")
    out = kit.evaluate(kit_context(tmp_path, checks, last_ok=ok_since(1)))
    assert out["decision"] == "run" and "state" in out["reason"]


def test_a_broken_context_runs_rather_than_guessing(capsys):
    assert kit.main(["gatekit", "{not json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["decision"] == "run"


def test_an_admit_reason_runs_whatever_the_checks_say_and_keeps_their_answers(tmp_path):
    out = kit.evaluate(kit_context(tmp_path, [{"id": "w", "kind": "max_quiet", "days": 3}],
                                   last_ok=ok_since(1)) | {"admit_reason": "pending inbox"})
    assert out["decision"] == "run" and out["reason"].startswith("pending inbox")
    assert out["checks"][0]["id"] == "w" and out["checks"][0]["work"] is False


def test_testing_the_gate_reports_without_running(api_client, make_routine):
    c, tmp = api_client
    make_routine("tested")
    out = c.post("/api/routines/tested/gate/test",
                 json={"run_gate": {"checks": [{"kind": "max_quiet", "days": 5}]}}).json()
    assert out["decision"] == "run"                      # no ok run yet: nothing to compare
    assert out["checks"][0]["kind"] == "max_quiet"
    assert not (tmp / "routines/tested/runs").exists()   # a test is never a run
