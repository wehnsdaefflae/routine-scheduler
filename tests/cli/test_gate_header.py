"""A gate nobody can PREPARE is a defect of the config, found before a fire pays for it: the
header the daemon refuses at fire time is refused by `rsched validate` too, out of one shared
checker, because a built-in admission reason can keep an unreachable predicate hidden for days
and the fire that finally reaches it dies before turn 0."""
from types import SimpleNamespace

import pytest
import yaml

from helpers import declare_outcome
from rsched.cli import validate
from rsched.config.rungate import RunGateConfig
from rsched.scheduling.gates import admit_script

GOOD = '"""gate — is there work?\nnet: none\n"""\nprint(\'{"version":1,"decision":"skip"}\')\n'


def _gated(d, body, *, kind="script"):
    (d / "scripts").mkdir(exist_ok=True)
    (d / "scripts" / "admit.py").write_text(body, encoding="utf-8")
    raw = yaml.safe_load((d / "routine.yaml").read_text(encoding="utf-8"))
    raw["run_gate"] = {"enabled": True, "checks": [{"id": "admit", "kind": kind}]}
    (d / "routine.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    return d


@pytest.mark.parametrize(("body", "expected"), [
    (GOOD, ""),
    ('"""gate\ncalls: web-request\n"""\n', "calls: is not supported"),
    ('"""gate\nnet: inbound\n"""\n', "invalid gate net declaration"),
    ('"""gate\nfs: none\nfs: roots\n"""\n', "duplicate gate fs declaration"),
    ('"""gate\nfs: garbage\n"""\n', "invalid gate filesystem declaration"),
])
def test_header_problems_names_each_refusal(tmp_path, body, expected):
    """One sentence per refusal, and a clean header produces none."""
    root = tmp_path / "r"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "admit.py").write_text(body, encoding="utf-8")
    problems = admit_script.header_problems(root, tmp_path / "lib")
    assert (expected in " ".join(problems)) if expected else not problems, problems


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
    """A leftover admit.py under a gate that asks no `script` check is prepared by nothing, so
    its header is not a defect in anything."""
    cfg = SimpleNamespace(run_gate=RunGateConfig(enabled=enabled, checks=checks))
    assert admit_script.asks_a_script(cfg) is asks
    assert admit_script.asks_a_script(SimpleNamespace(run_gate=None)) is False


def test_validate_refuses_to_call_an_unpreparable_gate_flyable(cli_server, make_routine, capsys):
    """The whole point: `validate` answers "is this FLYABLE?", and a routine whose gate
    admission will refuse is not — however well-formed its routine.yaml is."""
    _gated(make_routine(slug="dark"), '"""gate\ncalls: web-request\n"""\n')

    assert validate.cmd_validate(SimpleNamespace(routine="dark")) == 1
    out = capsys.readouterr().out
    assert "dark: PROBLEMS" in out
    assert "its run gate cannot be prepared" in out
    assert "calls: is not supported for admission gates" in out


def test_a_preparable_gate_adds_no_row(cli_server, make_routine, capsys):
    """And the other half, or the check would simply fail everyone with a gate."""
    declare_outcome(_gated(make_routine(slug="fine"), GOOD))

    assert validate.cmd_validate(SimpleNamespace(routine="fine")) == 0
    out = capsys.readouterr().out
    assert "fine: ok" in out
    assert "run gate cannot be prepared" not in out
