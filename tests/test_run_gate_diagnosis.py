"""A gate that dies says WHY on the surfaces an operator reads, not only in its run directory:
status.json, result.md and the health stream carried `gate exited rc=1` while the sentence that
explained it sat in `gate-stderr.txt` beside them, so fleet health reported an exit code and no
cause."""
import json

from gate_admission import finish, script
from rsched.daemon import run_gate
from rsched.paths import read_json


def test_the_last_stderr_line_rides_the_exit_code():
    """The unit: a traceback ends with the exception that caused it, so the LAST non-empty
    line is the diagnosis; an empty stream adds nothing rather than an empty dash."""
    assert run_gate._diagnosis(bytearray(b"")) == ""
    assert run_gate._diagnosis(bytearray(b"  \n\n")) == ""
    said = run_gate._diagnosis(bytearray(b"--- script\nTraceback\nGateError: calls: is not\n"))
    assert said == " — GateError: calls: is not"
    assert len(run_gate._diagnosis(bytearray(b"x" * 9000))) <= 403


async def test_a_dead_gates_reason_reaches_status_and_the_health_stream(setup_gate):
    """The whole path: an admit.py that raises names its exception where the operator looks —
    driven by `raise RuntimeError(...)` rather than a header defect, so what is pinned is the
    diagnosis reaching the surfaces and not any one rejection's wording."""
    cfg, server, runner = setup_gate
    script(cfg, 'raise RuntimeError("the queue file is unreadable")')
    _, run, st = await finish(runner, cfg)

    assert st["state"] == "failed"
    assert "the queue file is unreadable" in st["summary"], st["summary"]
    assert "the queue file is unreadable" in (run.run_dir / "result.md").read_text()
    gate = read_json(run.run_dir / "gate.json")
    assert gate["decision"] == "error"
    assert "the queue file is unreadable" in gate["reason"], gate["reason"]

    stream = server.routines_home / ".control" / "health-events.jsonl"
    events = [json.loads(x) for x in stream.read_text(encoding="utf-8").splitlines() if x.strip()]
    failed = [e for e in events if e["event"] == "run_failed"]
    assert len(failed) == 1
    assert "the queue file is unreadable" in failed[0]["detail"], failed[0]["detail"]
