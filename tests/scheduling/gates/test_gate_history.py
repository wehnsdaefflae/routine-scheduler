"""What a routine's gate has done over its last fires, and who is told: a check that always finds
work, one that could never be read, and fires whose gate decided nothing, each named apart because
each has another remedy.
"""

from __future__ import annotations

from types import SimpleNamespace

from rsched.config import RoutineConfig
from rsched.config.rungate import RunGateConfig
from rsched.core.paths import atomic_write_json
from rsched.engine.prompt import gate_digest
from rsched.measures import gate_yield
from rsched.scheduling.gates import next_gate
from rsched.setup.routine import gate_nodes

FLOOR = {"kind": "max_quiet", "days": 14, "id": "heartbeat"}


def _cfg(tmp_path, *checks, enabled=True) -> RoutineConfig:
    return RoutineConfig(slug="r", dir=tmp_path, run_gate=RunGateConfig(
        enabled=enabled, checks=list(checks)))


def _fire(d, ts, decision, checks, source="routine"):
    """One fire's gate record."""
    rd = d / "runs" / ts
    rd.mkdir(parents=True)
    atomic_write_json(rd / "gate.json", {"decision": decision, "reason": "r", "checks": checks,
                                         **({"source": {"kind": source}} if checks else {})})


def _always(n, d):
    """`n` fires whose script found work, beside a backstop that did too, as it is meant to."""
    for i in range(n):
        _fire(d, f"2026110{i}-060000", "run", [
            {"id": "queue", "kind": "script", "work": True, "reason": "3 queued"},
            {"id": "heartbeat", "kind": "max_quiet", "work": True, "reason": "3 days"}])


def _unreadable(n, d):
    """`n` fires whose one check could not be read, and so admitted by ignorance."""
    for i in range(n):
        _fire(d, f"2026112{i}-060000", "run", [
            {"id": "issues", "kind": "http", "work": True, "unknown": True,
             "reason": "could not check — HTTP 422"}])


def test_a_check_that_always_finds_work_is_named_and_the_backstop_is_not(tmp_path):
    _always(gate_yield.MIN_ASKS, tmp_path)
    _fire(tmp_path, "20261109-060000", "run", [])                   # a built-in reason
    _fire(tmp_path, "20261110-060000", "skip", [
        {"id": "airs", "kind": "dates", "work": False, "reason": "not yet"}], source="run")
    r = gate_yield.reading(tmp_path)
    assert (r["judged"], r["skipped"], r["before_checks"]) == (7, 1, 1)
    assert r["run_written"] == {"fires": 1, "skipped": 1}
    assert [c["id"] for c in r["never_idle"]] == ["queue"]


def test_fewer_asks_than_the_minimum_are_an_anecdote(tmp_path):
    _always(gate_yield.MIN_ASKS - 1, tmp_path)
    assert gate_yield.reading(tmp_path)["never_idle"] == []


def test_the_setup_surface_names_a_check_that_never_let_a_fire_skip(tmp_path):
    _always(gate_yield.MIN_ASKS, tmp_path)
    server = SimpleNamespace(routines_home=tmp_path.parent, conversations_home=None)
    [node] = gate_nodes(server, _cfg(tmp_path, FLOOR))
    assert node["id"] == "gate:queue" and node["severity"] == "note"
    assert node["fix"] == {"kind": "edit_gate", "check": "queue"}
    assert gate_nodes(server, _cfg(tmp_path, FLOOR, enabled=False)) == []


def test_a_check_that_could_never_be_read_is_a_finding_of_its_own(tmp_path):
    """It answers work on every ask, so it looks like a busy one, and the remedy is the opposite:
    mend or drop it, not narrow it. `never_idle` must not claim it too."""
    _unreadable(gate_yield.MIN_ASKS, tmp_path)
    r = gate_yield.reading(tmp_path)
    assert [c["id"] for c in r["always_unknown"]] == ["issues"]
    assert r["always_unknown"][0]["unknown"] == r["always_unknown"][0]["asked"]
    assert r["never_idle"] == []


def test_a_check_that_was_merely_sometimes_unreadable_is_not_that_finding(tmp_path):
    """One bad morning is not a broken check."""
    _unreadable(gate_yield.MIN_UNKNOWN_ASKS, tmp_path)
    _fire(tmp_path, "20261130-060000", "skip", [
        {"id": "issues", "kind": "http", "work": False, "reason": "no new issues"}])
    assert gate_yield.reading(tmp_path)["always_unknown"] == []


def test_a_gate_that_decided_nothing_is_counted_apart_from_one_that_admitted(tmp_path):
    """Past its deadline or cancelled, it asked no check at all."""
    _always(gate_yield.MIN_ASKS, tmp_path)
    _fire(tmp_path, "20261115-060000", "error", [])
    _fire(tmp_path, "20261116-060000", "error", [])
    r = gate_yield.reading(tmp_path)
    assert r["errored"] == 2
    assert r["judged"] == gate_yield.MIN_ASKS          # an error judged nothing
    assert r["before_checks"] == 0                     # …and is not an admission either


def test_the_surface_names_an_unreadable_check_with_its_own_remedy(tmp_path):
    """The operator reads this, not gate.json: "answered work on all its asks" would hide it."""
    _unreadable(gate_yield.MIN_ASKS, tmp_path)
    server = SimpleNamespace(routines_home=tmp_path.parent, conversations_home=None)
    [node] = gate_nodes(server, _cfg(tmp_path, FLOOR))
    assert node["id"] == "gate-unknown:issues" and node["severity"] == "note"
    assert "could not be READ" in node["why"]
    assert node["fix"] == {"kind": "edit_gate", "check": "issues"}


def test_the_digest_tells_the_run_about_both(tmp_path):
    """The run writing the next fire's gate is the other reader of the same two facts."""
    _unreadable(gate_yield.MIN_ASKS, tmp_path)
    _fire(tmp_path, "20261115-060000", "error", [])
    block = gate_digest.section(_cfg(tmp_path, FLOOR))
    assert "issues (http) was unreadable on all 5 asks" in block
    assert "1 fires whose gate decided nothing at all" in block


def test_the_run_is_asked_for_the_next_fires_gate_only_where_it_can_take_effect(tmp_path):
    _always(gate_yield.MIN_ASKS, tmp_path)
    block = gate_digest.section(_cfg(tmp_path, FLOOR, {"kind": "script"}))
    assert block.startswith("NEXT FIRE'S GATE (state/next-gate.json")
    assert "max_quiet backstop of 14 days" in block
    assert "queue (script) answered work on all 5 asks" in block
    assert "  - mail(host*," in block and "  - script(" not in block
    assert gate_digest.section(_cfg(tmp_path, {"kind": "script"})) == ""      # no floor
    assert gate_digest.section(_cfg(tmp_path, FLOOR, enabled=False)) == ""
    (tmp_path / "state").mkdir()
    atomic_write_json(tmp_path / next_gate.FILE, {"checks": [{"kind": "max_quiet", "days": 99}]})
    assert "the written one is set aside: max_quiet 99 days" in gate_digest.section(
        _cfg(tmp_path, FLOOR))
