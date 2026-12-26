"""A finish gate that RAISES must not cost the run the summary it authored: the finish stands, and
the failure is filed as its own health event."""

import pytest

from helpers import health_events, server_for
from rsched.core.paths import read_json
from rsched.engine.finish import finishstands, gate
from rsched.engine.loop.control import RunAborted
from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events

TS = "20260101-000000"
STALE_IMPORT = "module 'rsched.engine.finish.verifier' has no attribute 'unentered'"


def probe(say="Doing work."):
    return {"say": say, "kind": "util", "name": "nope", "args": []}


def exploding_gate(loop, action, ctx):
    """What an old caller meets in a module a release replaced under it."""
    raise AttributeError(STALE_IMPORT)


# ---- through real runs ----------------------------------------------

def test_a_raising_finish_gate_still_records_the_authored_summary(make_routine, scripted,
                                                                  monkeypatch):
    """The run ends `ok` on ITS OWN summary and writes result.md."""
    monkeypatch.setattr(gate, "check_finish", exploding_gate)
    d = make_routine(slug="gateboom")
    scripted([probe(), {"say": "done", "kind": "finish", "status": "ok",
                        "summary": "shipped 0.402.0 and 0.403.0, both gated green"}])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)

    assert status == "ok"                       # not a crash, not partial
    result = (run_dir / "result.md").read_text(encoding="utf-8")
    assert result.startswith("shipped 0.402.0 and 0.403.0, both gated green")
    events, _ = read_events(run_dir / "transcript.jsonl")
    fin = next(e for e in events if e["type"] == "finish")
    assert fin["payload"]["authored"] is True   # the model's words, not an engine string
    assert read_json(run_dir / "status.json")["outcome"] == "ok"


def test_the_failure_is_its_own_health_event_naming_the_cause(make_routine, scripted,
                                                             monkeypatch):
    """Distinguishable from a gate that ran and rejected — with enough of the traceback to recognise
    it without opening the transcript."""
    monkeypatch.setattr(gate, "check_finish", exploding_gate)
    d = make_routine(slug="gateboom2")
    scripted([probe(), {"say": "done", "kind": "finish", "status": "partial",
                        "summary": "one release shipped"}])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)

    assert status == "partial"                  # the run's own status, carried through
    rows = health_events(d.parent, event=finishstands.EVENT, routine="gateboom2")
    assert len(rows) == 1
    assert "unentered" in rows[0]["detail"] and "STOOD" in rows[0]["detail"]
    assert rows[0]["status"] == "partial"

    events, _ = read_events(run_dir / "transcript.jsonl")
    errors = [e for e in events if e["type"] == "error"
              and e["payload"].get("where") == "finishgate"]
    assert len(errors) == 1 and errors[0]["payload"]["stood"] is True


def test_a_gate_that_defers_is_untouched(make_routine, scripted, monkeypatch):
    """The guard must not turn a REJECTION into a pass: a gate returning None still sends the
    run round again, and files no health event. A guard that swallowed verdicts would be worse
    than the crash it replaces."""
    real = gate.check_finish
    calls = {"n": 0}

    def deferring_once(loop, action, ctx):
        calls["n"] += 1
        return None if calls["n"] == 1 else real(loop, action, ctx)

    monkeypatch.setattr(gate, "check_finish", deferring_once)
    d = make_routine(slug="gatedefer")
    scripted([probe(),
              {"say": "done", "kind": "finish", "status": "ok", "summary": "first try"},
              {"say": "again", "kind": "finish", "status": "ok", "summary": "second try"}])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)

    assert status == "ok" and calls["n"] == 2
    assert (run_dir / "result.md").read_text(encoding="utf-8").startswith("second try")
    assert health_events(d.parent, event=finishstands.EVENT) == []


def test_an_abort_is_not_a_guard_failure(monkeypatch):
    """RunAborted and the interpreter's own exits pass straight through: those are the engine
    being stopped on purpose, and swallowing one would make a run unkillable at its finish."""
    def aborting(loop, action, ctx):
        raise RunAborted("stop")

    monkeypatch.setattr(gate, "check_finish", aborting)
    with pytest.raises(RunAborted):
        finishstands.check_finish_or_stand(None, {"status": "ok", "summary": "x"}, None)


def test_the_event_is_not_cooled_down_as_a_standing_condition():
    """The cooldown governs STANDING CONDITIONS only. Two broken finishes are two facts — the second
    must never be dropped as a repeat of the first."""
    from rsched.health.vocab import REPEAT_COOLDOWN_HOURS

    assert finishstands.EVENT not in REPEAT_COOLDOWN_HOURS


def test_the_health_detail_names_the_error_and_the_frame():
    formatted = ("Traceback (most recent call last):\n"
                 '  File "/x/finishgate.py", line 239, in check_finish\n'
                 "    early = verifier.unentered(claims)\n"
                 f"AttributeError: {STALE_IMPORT}\n")
    line = finishstands._one_line(formatted)
    assert "unentered" in line and "finishgate.py" in line and len(line) <= 500
    assert finishstands._one_line("") == "the finish gate raised"
