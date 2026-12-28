"""What a routine's gate has done over its last fires, and who is told: a check that always finds
work, one that could never be read, one that came within reach of the gate's own deadline, and
fires whose gate decided nothing, each named apart because each has another remedy.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.config import RoutineConfig
from rsched.config.rungate import RunGateConfig
from rsched.core.paths import atomic_write_json
from rsched.engine.prompt import gate_digest
from rsched.measures import gate_yield
from rsched.runs.gate_history import verdict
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
    assert (r["run_written"]["fires"], r["run_written"]["skipped"]) == (1, 1)
    assert [c["id"] for c in r["never_idle"]] == ["queue"]
    assert [c["id"] for c in r["run_written"]["checks"]] == ["airs"]   # counted apart, not with
    assert [c["id"] for c in r["checks"]] == ["queue", "heartbeat"]


def _written(n, d, **check):
    """`n` fires judged by a gate a RUN wrote, carrying one check of its own."""
    for i in range(n):
        _fire(d, f"2026121{i}-060000", "run",
              [{"id": "deployer", "kind": "http", "work": True, "reason": "a new event",
                **check}], source="run")


def test_a_written_check_that_never_let_a_fire_skip_is_found_and_named_apart(tmp_path):
    """A written gate is what the digest asks every run to write, so a diagnosis blind to it is
    blind where it is most asked for — and its rows are read against the fires it was written
    into, never against the window."""
    _written(gate_yield.MIN_ASKS, tmp_path)
    _always(gate_yield.MIN_ASKS, tmp_path)
    r = gate_yield.reading(tmp_path)
    [written] = r["run_written"]["never_idle"]
    assert (written["id"], written["asked"]) == ("deployer", gate_yield.MIN_ASKS)
    assert [c["id"] for c in r["never_idle"]] == ["queue"]        # the routine's own, unmixed
    assert r["run_written"]["always_unknown"] == []
    line = next(x for x in gate_digest.section(_cfg(tmp_path, FLOOR)).splitlines()
                if "A WRITTEN check that never let a fire skip" in x)
    assert "deployer (http)" in line and f"all {gate_yield.MIN_ASKS} asks" in line


def test_a_written_check_that_could_never_be_read_is_the_other_finding(tmp_path):
    """The same two diagnoses, the same opposite remedies — and the operator's setup surface
    stays the ROUTINE's own checks: a written one is the run's to fix, not a config row."""
    _written(gate_yield.MIN_ASKS, tmp_path, unknown=True, reason="could not check — HTTP 422")
    r = gate_yield.reading(tmp_path)
    assert [c["id"] for c in r["run_written"]["always_unknown"]] == ["deployer"]
    assert r["run_written"]["never_idle"] == []
    assert "A WRITTEN check that could not be READ at all" in \
        gate_digest.section(_cfg(tmp_path, FLOOR))
    server = SimpleNamespace(routines_home=tmp_path.parent, conversations_home=None)
    assert gate_nodes(server, _cfg(tmp_path, FLOOR)) == []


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


# ---- what each check COST ---------------------------------------------------------------------

def _slow(d, took, *, n=1, kind="url_changed", timeout=30):
    """`n` fires whose one check answered after `took` seconds. Returns a gate of `timeout`s."""
    for i in range(n):
        _fire(d, f"2026120{i}-060000", "skip", [
            {"id": "feed", "kind": kind, "work": False, "reason": "unchanged",
             "elapsed_s": took}])
    return RunGateConfig(enabled=True, checks=[FLOOR], timeout_s=timeout)


def test_the_projection_carries_what_a_check_cost_to_its_readers(tmp_path):
    """The read model projects each check row through a WHITELIST, so a key it does not name
    reaches NO reader however faithfully the gate recorded it. `elapsed_s` is the only way a
    reader learns a check's own cost, so it must survive the projection."""
    _fire(tmp_path, "20261201-060000", "skip", [
        {"id": "feed", "kind": "url_changed", "work": False, "reason": "unchanged",
         "elapsed_s": 21.5}])
    [row] = verdict(tmp_path / "runs" / "20261201-060000")["checks"]
    assert row["elapsed_s"] == 21.5


def test_a_fire_recorded_before_checks_were_timed_reads_as_untimed_not_as_instant(tmp_path):
    """0.0 would claim the check was instant, which is the one reading that hides a slow check
    for good; a negative figure is no measurement either, the kit's clock being monotonic."""
    _fire(tmp_path, "20261201-060000", "skip", [
        {"id": "old", "kind": "dates", "work": False, "reason": "not yet"},
        {"id": "bad", "kind": "dates", "work": False, "reason": "not yet", "elapsed_s": -3},
        {"id": "text", "kind": "dates", "work": False, "reason": "not yet", "elapsed_s": "9"}])
    assert [c["elapsed_s"] for c in verdict(tmp_path / "runs" / "20261201-060000")["checks"]] == [
        None, None, None]
    assert gate_yield.reading(tmp_path)["checks"][0]["slowest"] is None


def test_a_checks_cost_is_read_off_its_slowest_ask_not_its_average(tmp_path):
    """The gate is lost by its WORST ask: an average over twenty fires hides the one that will."""
    _fire(tmp_path, "20261201-060000", "skip", [
        {"id": "feed", "kind": "url_changed", "work": False, "reason": "u", "elapsed_s": 0.4}])
    _fire(tmp_path, "20261202-060000", "skip", [
        {"id": "feed", "kind": "url_changed", "work": False, "reason": "u", "elapsed_s": 19.0}])
    [row] = gate_yield.reading(tmp_path)["checks"]
    assert (row["asked"], row["slowest"]) == (2, 19.0)


@pytest.mark.parametrize(("took", "timeout", "named"), [
    (19.0, 30, True),            # past half the deadline
    (15.0, 30, True),            # exactly the margin
    (14.0, 30, False),
    (0.6, 1, True),              # the margin is a FRACTION: the same 0.6s on a 1s deadline…
    (0.6, 300, False),           # …says nothing at all on a 300s one
])
def test_near_the_deadline_is_a_fraction_of_the_gates_own_deadline(tmp_path, took, timeout,
                                                                   named):
    """Deadlines in this fleet run from 1s to 300s, so any fixed count of seconds is either
    silent on the short gates or shouting on the long ones."""
    gate = _slow(tmp_path, took, timeout=timeout)
    checks = gate_yield.reading(tmp_path)["checks"]
    assert bool(gate_yield.near_deadline(checks, gate.timeout_s)) is named


def test_the_setup_surface_names_a_check_that_comes_near_the_deadline(tmp_path):
    """The operator reads this page, not gate.json: a check at 44s of a 45s deadline and one at
    0.3s are identical in every other field the record carries."""
    gate = _slow(tmp_path, 22.0, timeout=30)
    server = SimpleNamespace(routines_home=tmp_path.parent, conversations_home=None)
    cfg = RoutineConfig(slug="r", dir=tmp_path, run_gate=gate)
    [node] = gate_nodes(server, cfg)
    assert node["id"] == "gate-slow:feed" and node["severity"] == "note"
    assert "22.0s of the gate's 30s deadline" in node["why"]
    assert node["fix"] == {"kind": "edit_gate", "check": "feed"}
    # a quick check is nobody's business
    fast = RoutineConfig(slug="r", dir=tmp_path,
                         run_gate=RunGateConfig(enabled=True, checks=[FLOOR], timeout_s=300))
    assert gate_nodes(server, fast) == []


def test_the_digest_tells_the_run_what_its_slowest_check_costs(tmp_path):
    """The run writing the next fire's gate decides which checks to keep, so it is told the same
    figure by the same predicate — two readers cannot drift apart on one check's cost."""
    gate = _slow(tmp_path, 22.0, timeout=30)
    block = gate_digest.section(RoutineConfig(slug="r", dir=tmp_path, run_gate=RunGateConfig(
        enabled=True, checks=[FLOOR], timeout_s=gate.timeout_s)))
    assert "feed (url_changed) spent 22.0s of the 30s deadline on its slowest ask" in block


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
