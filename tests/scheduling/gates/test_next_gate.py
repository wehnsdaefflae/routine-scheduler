"""The checks a run writes for its NEXT fire (`state/next-gate.json`): they replace the routine's
own, under a floor the run may tighten and never loosen, and a file that cannot be used is set
aside with its reason.
"""

from __future__ import annotations

import json

import pytest

from gate_admission import earlier, fake_engine, finish, ok_run, script, use
from rsched.config import RoutineConfig
from rsched.config.rungate import RunGateConfig
from rsched.core.paths import read_json
from rsched.daemon import engine_process
from rsched.engine.prompt import gate_digest
from rsched.scheduling.gates import next_gate

FLOOR = {"kind": "max_quiet", "days": 14, "id": "heartbeat"}


def _cfg(tmp_path, *checks, enabled=True, run_written=True) -> RoutineConfig:
    return RoutineConfig(slug="r", dir=tmp_path, run_gate=RunGateConfig(
        enabled=enabled, checks=list(checks), run_written=run_written))


def _write(d, doc) -> None:
    (d / "state").mkdir(exist_ok=True)
    (d / next_gate.FILE).write_text(json.dumps(doc) if not isinstance(doc, str) else doc)


def test_no_file_or_an_empty_list_hands_the_fire_to_the_routines_gate(tmp_path):
    cfg = _cfg(tmp_path, FLOOR, {"kind": "weekdays", "days": [0]})
    assert next_gate.compose(cfg) == (list(cfg.run_gate.checks), {"kind": "routine"})
    _write(tmp_path, {"why": "nothing", "checks": []})
    assert next_gate.compose(cfg)[1] == {"kind": "routine"}


def test_a_written_gate_replaces_the_routines_checks_and_keeps_its_floor(tmp_path):
    cfg = _cfg(tmp_path, FLOOR, {"kind": "weekdays", "days": [0]})
    mine = {"kind": "dates", "from": "2026-11-14", "id": "air-date"}
    _write(tmp_path, {"why": "the queued episodes air on the 14th", "checks": [mine]})
    checks, source = next_gate.compose(cfg)
    assert checks == [mine, {"kind": "max_quiet", "id": "backstop", "days": 14}]
    assert source["kind"] == "run" and source["checks"] == checks
    assert source["why"] == "the queued episodes air on the 14th" and source["written"]


def test_a_run_may_shorten_the_backstop_and_never_lengthen_it(tmp_path):
    cfg = _cfg(tmp_path, FLOOR)
    _write(tmp_path, {"checks": [{"kind": "max_quiet", "days": 3}]})
    assert next_gate.compose(cfg)[0] == [{"kind": "max_quiet", "id": "backstop", "days": 3}]
    _write(tmp_path, {"checks": [{"kind": "max_quiet", "days": 30}]})
    checks, source = next_gate.compose(cfg)
    assert checks == [FLOOR] and "never lengthen" in source["rejected"]


@pytest.mark.parametrize(("doc", "says"), [
    ("{not json", "does not parse"),
    ({"checks": "mail"}, "`checks` list"),
    ({"checks": [{"kind": "script"}]}, "routine's own predicate"),
    ({"checks": [{"kind": "mail"}]}, "mail needs 'host'"),
    ({"checks": [{"kind": "weekdays", "days": 3}]}, "days must be a list"),
    ({"checks": [{"kind": ["mail"]}]}, "unknown kind"),
    ({"checks": [{"kind": "weekdays", "days": [0]}] * 13}, "at most 12"),
])
def test_a_written_gate_that_cannot_be_used_is_set_aside_with_its_reason(tmp_path, doc, says):
    cfg = _cfg(tmp_path, FLOOR)
    _write(tmp_path, doc)
    checks, source = next_gate.compose(cfg)
    assert checks == [FLOOR] and source["kind"] == "routine"
    assert says in source["rejected"], source["rejected"]


def test_a_written_folder_check_pointed_at_a_file_is_set_aside_rather_than_admitting_forever(
        tmp_path):
    """The live specimen of D355: a run wrote `files_changed` over its own state FILE. The
    check raises on every ask, unknown counts as work, and so every fire of that routine was
    admitted by ignorance — invisibly, because the gate's other reasons usually admit it
    anyway. The routine's own gate applies instead, and the fire records why.
    """
    cfg = _cfg(tmp_path, FLOOR, {"kind": "weekdays", "days": [0]})
    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state/seedbox_state.json").write_text("{}")
    _write(tmp_path, {"why": "watch the seedbox", "checks": [
        {"id": "seedbox-or-local-changed", "kind": "files_changed",
         "paths": ["state/seedbox_state.json"]}]})
    checks, source = next_gate.compose(cfg)
    assert checks == list(cfg.run_gate.checks)
    assert "seedbox-or-local-changed" in source["rejected"] and "is a FILE" in source["rejected"]


def test_a_written_check_naming_a_folder_that_is_not_there_yet_still_stands(tmp_path):
    """Only a regular file is the mistake. A folder the next run creates is a legitimate
    thing to watch, and the check answers "no work" until it exists."""
    cfg = _cfg(tmp_path, FLOOR)
    _write(tmp_path, {"why": "watch the intake", "checks": [
        {"id": "intake", "kind": "files_changed", "paths": ["inbox"]}]})
    assert next_gate.compose(cfg)[1]["kind"] == "run"


def test_the_operators_switch_turns_written_gates_off_and_stops_asking_for_them(tmp_path):
    """Ignored, not even reported as set aside, and no run is asked to write one."""
    cfg = _cfg(tmp_path, FLOOR, run_written=False)
    _write(tmp_path, {"checks": [{"kind": "weekdays", "days": [1]}]})
    assert next_gate.compose(cfg) == ([FLOOR], {"kind": "routine"})
    assert gate_digest.section(cfg) == ""
    assert RunGateConfig().run_written is True          # on unless the operator says otherwise


def test_a_routine_gate_without_a_floor_takes_no_written_gate(tmp_path):
    """The floor bounds a written gate's one dangerous mistake, forgetting a source of work."""
    cfg = _cfg(tmp_path, {"kind": "weekdays", "days": [0]})
    _write(tmp_path, {"checks": [{"kind": "weekdays", "days": [1]}]})
    assert "no max_quiet backstop" in next_gate.compose(cfg)[1]["rejected"]


def test_the_job_ledger_reads_the_checks_the_fire_actually_asked():
    mine = [{"kind": "weekdays", "days": [0], "id": "w", "job": "a"}]
    routine = [{"kind": "weekdays", "days": [1], "id": "x", "job": "b"}]
    assert next_gate.checks_in_force(routine, {"source": {"kind": "run", "checks": mine}}) \
        == mine
    assert next_gate.checks_in_force(routine, {"source": {"kind": "routine"}}) == routine
    assert next_gate.checks_in_force(routine, None) == routine


# ---- through a real fire ---------------------------------------------------------------------


async def test_a_written_gate_skips_where_the_routines_would_have_run(setup_gate, monkeypatch):
    """The routine's script always says work; the run's own gate says when there will be some."""
    cfg, _, runner = setup_gate
    use(cfg, {"kind": "script"}, FLOOR)
    script(cfg, 'print(\'{"version":1,"decision":"run","reason":"3 queued requests"}\')')
    ok_run(cfg, earlier())
    _write(cfg.dir, {"why": "nothing airs before the 30th",
                     "checks": [{"kind": "dates", "from": "2099-12-30", "id": "airs"}]})
    monkeypatch.setattr(engine_process, "engine_cmd", lambda *a, **k: pytest.fail("engine boot"))
    _, run, st = await finish(runner, cfg)
    assert st["outcome"] == "skipped"
    gate = read_json(run.run_dir / "gate.json")
    assert gate["source"]["kind"] == "run"
    assert [c["id"] for c in gate["checks"]] == ["airs", "backstop"]


async def test_a_written_check_that_finds_work_admits_and_says_whose_it_was(setup_gate,
                                                                          monkeypatch):
    cfg, _, runner = setup_gate
    use(cfg, FLOOR)
    ok_run(cfg, earlier())
    _write(cfg.dir, {"checks": [{"kind": "dates", "from": "2026-01-01", "id": "due",
                                 "job": "a"}]})
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg)
    assert marker.exists()
    gate = read_json(run.run_dir / "gate.json")
    assert gate["decision"] == "run" and gate["source"]["kind"] == "run"
    assert next_gate.checks_in_force([FLOOR], gate)[0]["job"] == "a"


async def test_an_ungranted_path_sets_the_written_gate_aside_and_never_fails_the_fire(
        setup_gate, monkeypatch, tmp_path):
    cfg, _, runner = setup_gate
    use(cfg, FLOOR)
    ok_run(cfg, earlier())
    (tmp_path / "elsewhere").mkdir()
    _write(cfg.dir, {"checks": [{"kind": "files_changed", "paths": [str(tmp_path / "elsewhere")]}]})
    monkeypatch.setattr(engine_process, "engine_cmd", lambda *a, **k: pytest.fail("engine boot"))
    _, run, st = await finish(runner, cfg)
    assert st["outcome"] == "skipped"          # the routine's own floor, quiet, decided it
    source = read_json(run.run_dir / "gate.json")["source"]
    assert source["kind"] == "routine" and "outside this routine's" in source["rejected"]
