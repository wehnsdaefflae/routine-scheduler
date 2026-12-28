"""`rsched validate`: what fails the command (a config that does not parse, a setup row that
blocks, a run gate that cannot be prepared) and what is only said (a catalog it could not read, a
judge model that is no second opinion).
"""

from types import SimpleNamespace

import pytest
import yaml

from helpers import declare_outcome, server_config
from rsched.cli import main
from rsched.cli.judge_model import shared_model_note
from rsched.config.models import EndpointConfig, ModelConfig
from rsched.config.rungate import RunGateConfig
from rsched.scheduling.gates import admit_script


def _revise(routine_dir, **fields):
    path = routine_dir / "routine.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    path.write_text(yaml.safe_dump({**raw, **fields}), encoding="utf-8")
    return routine_dir


def test_one_broken_routine_fails_the_sweep_and_the_healthy_one_is_still_listed(
        cli_server, make_routine, capsys):
    declare_outcome(make_routine(slug="good"))
    _revise(make_routine(slug="broken"), description="",
            budgets={"max_turns": 5, "made_up_budget": 1})

    assert main(["validate", "good"]) == 0
    assert "good: ok" in capsys.readouterr().out

    assert main(["validate"]) == 1
    out = capsys.readouterr().out
    assert "broken: PROBLEMS" in out
    assert "made_up_budget" in out and "description is empty" in out
    assert "good: ok" in out


def test_a_setup_row_that_blocks_fails_the_command_and_a_note_does_not(cli_server, make_routine,
                                                                       capsys):
    """The same routine with and without the outcome contract the surface blocks on. Having no
    schedule is a note."""
    d = _revise(make_routine(slug="surfaced"), schedule={})
    assert main(["validate", "surfaced"]) == 1
    out = capsys.readouterr().out
    assert "surfaced: PROBLEMS" in out and "  FAIL " in out
    declare_outcome(d)
    assert main(["validate", "surfaced"]) == 0
    out = capsys.readouterr().out
    assert "  NOTE  schedule:none" in out and "  FAIL " not in out


def test_an_unreadable_catalog_is_said_once_and_accuses_no_routine(cli_server, make_routine,
                                                                   capsys):
    """A membership test against an empty catalog fails for everyone, and a jailed `validate`
    composes none because it cannot read secrets.env."""
    assert not cli_server.models
    declare_outcome(_revise(make_routine(slug="named"),
                            models={"main": "Opus", "tool_call": "Sonnet"}))

    assert main(["validate", "named"]) == 0
    out = capsys.readouterr().out
    assert "not in the model catalog" not in out
    assert out.count("model names not checked") == 1
    assert "named: ok" in out


# ---- the run gate ------------------------------------------------------------------------------

GOOD = '"""gate — is there work?\nnet: none\n"""\nprint(\'{"version":1,"decision":"skip"}\')\n'


def _gated(d, body):
    (d / "scripts").mkdir(exist_ok=True)
    (d / "scripts" / "admit.py").write_text(body, encoding="utf-8")
    return _revise(d, run_gate={"enabled": True, "checks": [{"id": "admit", "kind": "script"}]})


@pytest.mark.parametrize(("body", "expected"), [
    (GOOD, ""),
    ('"""gate\ncalls: web-request\n"""\n', "calls: is not supported"),
    ('"""gate\nnet: inbound\n"""\n', "invalid gate net declaration"),
    ('"""gate\nfs: none\nfs: roots\n"""\n', "duplicate gate fs declaration"),
    ('"""gate\nfs: garbage\n"""\n', "invalid gate filesystem declaration"),
])
def test_each_gate_header_the_daemon_would_refuse_is_named(tmp_path, body, expected):
    root = tmp_path / "r"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "admit.py").write_text(body, encoding="utf-8")
    problems = admit_script.header_problems(root, tmp_path / "lib")
    assert (expected in " ".join(problems)) if expected else not problems, problems


def test_a_folder_check_pointed_at_a_file_fails_the_command_where_its_author_looks(
        cli_server, make_routine, capsys):
    """Such a check raises on every ask, unknown counts as work, and the fire is admitted by
    ignorance — for as long as the config stands, and invisibly on any day the gate's other
    reasons would have admitted it anyway. Said once, here, or never (D355).
    """
    routine = make_routine(slug="watcher")
    declare_outcome(routine)
    (routine / "state").mkdir(exist_ok=True)
    (routine / "state/seedbox_state.json").write_text("{}", encoding="utf-8")
    _revise(routine, run_gate={"enabled": True, "checks": [
        {"id": "seedbox-or-local-changed", "kind": "files_changed",
         "paths": ["state/seedbox_state.json"]},
        {"id": "heartbeat", "kind": "max_quiet", "days": 7}]})

    assert main(["validate", "watcher"]) == 1
    out = capsys.readouterr().out
    assert "watcher: PROBLEMS" in out
    assert "seedbox-or-local-changed" in out and "is a FILE" in out


def test_a_missing_predicate_is_its_own_problem(tmp_path):
    (tmp_path / "scripts").mkdir()
    assert "missing" in admit_script.header_problems(tmp_path, tmp_path / "lib")[0]


@pytest.mark.parametrize(("checks", "enabled", "asks"), [
    ([{"kind": "script"}], True, True),
    ([{"kind": "max_quiet", "days": 1}, {"kind": "script"}], True, True),
    ([{"kind": "max_quiet", "days": 1}], True, False),
    ([{"kind": "script"}], False, False),
])
def test_only_a_live_script_check_is_governed(checks, enabled, asks):
    """A leftover admit.py under a gate that asks no `script` check is prepared by nothing."""
    cfg = SimpleNamespace(run_gate=RunGateConfig(enabled=enabled, checks=checks))
    assert admit_script.asks_a_script(cfg) is asks
    assert admit_script.asks_a_script(SimpleNamespace(run_gate=None)) is False


def test_a_gate_that_cannot_be_prepared_fails_the_command(cli_server, make_routine, capsys):
    """The fire that would find out may be days away."""
    _gated(make_routine(slug="dark"), '"""gate\ncalls: web-request\n"""\n')

    assert main(["validate", "dark"]) == 1
    out = capsys.readouterr().out
    assert "dark: PROBLEMS" in out
    assert "its run gate cannot be prepared" in out
    assert "calls: is not supported for admission gates" in out


def test_a_preparable_gate_adds_no_row(cli_server, make_routine, capsys):
    declare_outcome(_gated(make_routine(slug="fine"), GOOD))

    assert main(["validate", "fine"]) == 0
    out = capsys.readouterr().out
    assert "fine: ok" in out
    assert "run gate cannot be prepared" not in out


# ---- the claim judge ---------------------------------------------------------------------------


def _catalog(**ids: str):
    ep = {"p": EndpointConfig(name="p", kind="openai", base_url="https://p", key_var="K")}
    models = {name: ModelConfig(name=name, endpoint="p", model=mid) for name, mid in ids.items()}
    return server_config(models=models, endpoints=ep, system_model="Opus")


def test_two_unset_roles_judge_with_the_model_that_made_the_claims():
    line = shared_model_note(_catalog(Opus="vendor/opus"), {})
    assert line is not None
    assert "vendor/opus" in line and "both unset" in line


def test_two_catalog_names_for_one_provider_model_are_one_model():
    server = _catalog(Opus="vendor/opus", **{"Opus max": "vendor/opus"})
    line = shared_model_note(server, {"main": "Opus max", "tool_call": "Opus"})
    assert line is not None and "main 'Opus max', tool_call 'Opus'" in line


def test_a_different_verifier_model_or_an_unknown_name_says_nothing():
    server = _catalog(Opus="vendor/opus", Sonnet="vendor/sonnet")
    assert shared_model_note(server, {"tool_call": "Sonnet"}) is None
    assert shared_model_note(server, {"main": "Gone"}) is None
