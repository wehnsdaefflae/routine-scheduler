"""A gate that dies says WHY on the surfaces an operator reads, not only in its run directory:
status.json, result.md and the health stream carried `gate exited rc=1` while the sentence that
explained it sat in `gate-stderr.txt` beside them, so fleet health reported an exit code and no
cause."""
import json

from gate_admission import fake_engine, finish, script
from rsched.core.paths import read_json
from rsched.scheduling.gates import run_gate


def test_the_last_stderr_line_rides_the_exit_code():
    """The unit: a traceback ends with the exception that caused it, so the LAST non-empty
    line is the diagnosis; an empty stream adds nothing rather than an empty dash."""
    assert run_gate._diagnosis(bytearray(b"")) == ""
    assert run_gate._diagnosis(bytearray(b"  \n\n")) == ""
    said = run_gate._diagnosis(bytearray(b"--- script\nTraceback\nGateError: calls: is not\n"))
    assert said == " — GateError: calls: is not"
    assert len(run_gate._diagnosis(bytearray(b"x" * 9000))) <= 403


def test_every_protocol_clause_names_its_own_breach():
    """The unit: each rejection says what was wrong with THIS object, not what a correct one
    looks like. The subset clause is the one that must name itself — extra keys reject as hard
    as missing ones, and no wording of "expected version 1 run/skip" implies that."""
    three = {"version", "decision", "reason"}
    ok = {"version": 1, "decision": "run", "reason": "due"}
    assert run_gate._protocol_breach(ok, three) == ""
    assert "not a JSON object" in run_gate._protocol_breach([1], three)
    assert "missing decision, reason" in run_gate._protocol_breach({"version": 1}, three)
    assert run_gate._protocol_breach(ok | {"checks": []}, three | {"checks"}) == ""
    extra = run_gate._protocol_breach(ok | {"verdict": "x", "counts": 1}, three)
    assert "extra keys not allowed here: counts, verdict" in extra, extra
    assert "and nothing else" in extra
    assert "not 1" in run_gate._protocol_breach(ok | {"version": True}, three)
    assert "not run or skip" in run_gate._protocol_breach(ok | {"decision": "maybe"}, three)
    assert "not a string" in run_gate._protocol_breach(ok | {"reason": 3}, three)
    assert "0 characters" in run_gate._protocol_breach(ok | {"reason": "  "}, three)
    assert "1001 characters" in run_gate._protocol_breach(ok | {"reason": "x" * 1001}, three)


async def test_a_predicate_that_stamps_the_keys_onto_its_verdict_is_told_which_keys(
        setup_gate, monkeypatch):
    """The live failure this names: a predicate builds a rich verdict dict and stamps the three
    protocol keys onto it, so every VALUE is right and the key set is not. One routine lost four
    consecutive fires to it, the last one after a fix that its own selftest passed, because the
    refusal named the contract and never the breach."""
    cfg, _, runner = setup_gate
    script(cfg, 'import json; print(json.dumps({"counts": {"new": 0}, "verdict": "due", '
                '"version": 1, "decision": "run", "reason": "work waiting"}))')
    marker = fake_engine(monkeypatch, cfg)
    _, run, st = await finish(runner, cfg)

    assert marker.exists() and st.get("outcome") != "skipped"
    gate = read_json(run.run_dir / "gate.json")
    assert "extra keys not allowed here: counts, verdict" in gate["reason"], gate["reason"]
    assert "invalid gate protocol" in gate["reason"]


async def test_a_dead_gates_reason_reaches_the_record_and_the_health_stream(setup_gate,
                                                                            monkeypatch):
    """The whole path: an admit.py that raises names its exception where the operator looks —
    driven by `raise RuntimeError(...)` rather than a header defect, so what is pinned is the
    diagnosis reaching the surfaces and not any one rejection's wording. The fire is admitted,
    so the diagnosis lives in `gate.json` and the health row rather than in a killed run's
    summary: a run that RAN writes its own status, and overwriting it with the gate's failure
    would hide what the run then did."""
    cfg, server, runner = setup_gate
    script(cfg, 'raise RuntimeError("the queue file is unreadable")')
    marker = fake_engine(monkeypatch, cfg)
    _, run, st = await finish(runner, cfg)

    assert marker.exists() and st.get("outcome") != "skipped"
    gate = read_json(run.run_dir / "gate.json")
    assert gate["decision"] == "error"
    assert "the queue file is unreadable" in gate["reason"], gate["reason"]

    stream = server.routines_home / ".control" / "health-events.jsonl"
    events = [json.loads(x) for x in stream.read_text(encoding="utf-8").splitlines() if x.strip()]
    failed = [e for e in events if e["event"] == "fire_gate_failed"]
    assert len(failed) == 1
    assert "the queue file is unreadable" in failed[0]["detail"], failed[0]["detail"]
