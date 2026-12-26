"""The release gate's verdict (`deploy/gate/candidate_gate.py`): which stage is re-run and with
which selection, what a crash, a timeout or a pytest that never ran is called, and the exit codes
its callers branch on. Only a failure that reproduces is the candidate's."""

from __future__ import annotations

import json
import os
import time

import pytest

from gate_builders import (
    CHECKOUT,
    _gate_evidence,  # noqa: F401 — autouse: the evidence directory is the test's own
    load_gate,
    release,
    run_main,
    stage,
)

FAST = "tests/test_thing.py::test_flaky"
#: The browser suite names its parametrization, which pytest reports and cannot re-select on.
UI, UI_SELECTABLE = "tests/ui/test_x.py::test_y@browser", "tests/ui/test_x.py::test_y"
CRASHED = [["gw0", "tests/ui/t.py::crashed"]]
UNRESOLVED = [["gw5", "tests/ui/t.py::lost"]]


@pytest.mark.parametrize(("results", "verdict", "labels", "flaky", "real"), [
    ({"fast": stage("fast"), "ui": stage("ui")}, "green", ["fast", "ui"], [], []),
    # a cleared flake goes on to the browser stage, or a release ships whose console never ran
    ({"fast": stage("fast", exit_code=1, failed=[FAST]), "fast-serial": stage("fast-serial"),
      "ui": stage("ui")}, "flaky", ["fast", "fast-serial", "ui"], [FAST], []),
    # …and hides neither a real failure found later nor a second flake
    ({"fast": stage("fast", exit_code=1, failed=[FAST]), "fast-serial": stage("fast-serial"),
      "ui": stage("ui", exit_code=1, failed=[UI]),
      "ui-serial": stage("ui-serial", exit_code=1, failed=[UI_SELECTABLE])},
     "red", ["fast", "fast-serial", "ui", "ui-serial"], [FAST], [UI]),
    ({"fast": stage("fast", exit_code=1, failed=[FAST]), "fast-serial": stage("fast-serial"),
      "ui": stage("ui", exit_code=1, failed=[UI]), "ui-serial": stage("ui-serial")},
     "flaky", ["fast", "fast-serial", "ui", "ui-serial"], [FAST, UI], []),
    # a failure that reproduces ends the gate: a re-run may only downgrade what it cleared
    ({"fast": stage("fast", exit_code=1, failed=[FAST]),
      "fast-serial": stage("fast-serial", exit_code=1, failed=[FAST])},
     "red", ["fast", "fast-serial"], [], [FAST]),
    # …and so does one whose re-run never ran
    ({"fast": stage("fast", exit_code=1, failed=[FAST]),
      "fast-serial": stage("fast-serial", exit_code=4, invocation_error=True)},
     "red", ["fast", "fast-serial"], [], [FAST]),
    # exit 2 is an interrupted session: the suite after that failure never ran, so a clean re-run
    # of the one test says nothing about it, and the browser stage must not follow
    ({"fast": stage("fast", exit_code=2, failed=[FAST]), "fast-serial": stage("fast-serial")},
     "timeout", ["fast", "fast-serial"], [FAST], []),
    ({"fast": stage("fast", exit_code=2, failed=[FAST]),
      "fast-serial": stage("fast-serial", exit_code=1, failed=[FAST])},
     "red", ["fast", "fast-serial"], [], [FAST]),
    # pytest never ran: nothing is known about the candidate, and a red would demand its restore
    ({"fast": stage("fast", exit_code=1, invocation_error="the gate lock was still held")},
     "timeout", ["fast"], [], []),
    ({"fast": stage("fast", exit_code=4, invocation_error="pytest usage error (exit 4)")},
     "timeout", ["fast"], [], []),
], ids=["green", "a flake", "a flake then a real failure", "two flakes", "reproduced",
        "the re-run never ran", "interrupted and cleared", "interrupted and reproduced",
        "the lock was held", "a usage error"])
def test_a_release_is_judged_by_what_reproduces(results, verdict, labels, flaky, real):
    got = release(load_gate(), results)
    assert (got.verdict, got.labels, got.flaky, got.real) == (verdict, labels, flaky, real)


@pytest.mark.parametrize(("ui", "verdict", "flaky"), [
    # its node PASSED on another worker, so the ledger already holds the second opinion
    ({"crashed": CRASHED, "crash_note": "worker crashed: gw0 …"}, "flaky", [CRASHED[0][1]]),
    ({"crashed": CRASHED, "unfinished": UNRESOLVED}, "timeout", []),
    ({"unfinished": UNRESOLVED}, "timeout", []),
    ({"crashed": CRASHED, "failed": [UI]}, "red", []),
], ids=["only a crash", "a crash beside a lost node", "a lost node", "a crash beside a failure"])
def test_a_crashed_worker_is_a_flake_and_a_node_without_a_verdict_is_unknown(ui, verdict, flaky):
    got = release(load_gate(), {
        "ui": stage("ui", exit_code=1, **ui),
        "ui-serial": stage("ui-serial", exit_code=1, failed=[UI_SELECTABLE])}, first="ui")
    assert (got.verdict, got.flaky) == (verdict, flaky)
    assert got.labels == ["ui", *(["ui-serial"] if verdict == "red" else [])]


@pytest.mark.parametrize(("label", "node", "selection"), [
    ("fast", FAST, ["-n", "0", "--durations=15", FAST]),
    ("ui", UI, ["-n", "0", "-m", "ui", "--durations=15", UI_SELECTABLE]),
])
def test_a_stages_failures_are_rerun_serially_under_its_own_selection(label, node, selection):
    results = {"ui": stage("ui"), label: stage(label, exit_code=1, failed=[node]),
               f"{label}-serial": stage(label)}
    got = release(load_gate(), results, first=label)
    [serial] = [call for call in got.calls if call["label"] == f"{label}-serial"]
    assert serial["extra"] == selection


def test_a_quality_red_is_never_rerun():
    """A lint failure is deterministic, so a second run could only launder it."""
    gate = load_gate()
    got = release(gate, {}, first="quality", quality=stage("quality", exit_code=1,
                                                           failed=["ruff"]))
    assert (got.verdict, got.calls) == ("red", [])
    assert set(gate.RERUN_MARKER) == {"fast", "ui"}


@pytest.mark.parametrize(("fields", "verdict"), [
    ({}, "green"),
    ({"exit_code": 1, "failed": ["x"]}, "red"),
    ({"exit_code": 1, "timed_out": True}, "timeout"),
    ({"exit_code": 1, "unfinished": ["a"]}, "timeout"),
    ({"exit_code": 1, "crashed": CRASHED}, "flaky"),
    ({"exit_code": 1, "crashed": CRASHED, "failed": ["x"]}, "red"),
], ids=["green", "red", "timed out", "unfinished", "crashed", "crashed and failed"])
def test_a_tests_call_is_classified_like_a_stage(fields, verdict):
    assert load_gate()._tests_verdict(stage("tests", **fields)) == verdict


# ---- the progress ledger a verdict is folded from ----------------------------------------

def _folded(tmp_path, *rows) -> dict:
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("".join(row if isinstance(row, str) else json.dumps(row) + "\n"
                              for row in rows))
    return load_gate()._progress(ledger)


def _row(event, worker, **fields) -> dict:
    return {"event": event, "worker": worker, "nodeid": UI, **fields}


def test_a_node_that_passed_after_its_worker_died_is_a_crash_and_not_unfinished(tmp_path):
    folded = _folded(tmp_path, _row("start", "gw0"), _row("browser_diagnostic_failed", "gw0"),
                     _row("start", "gw11"),
                     *(_row("report", "gw11", phase=phase, outcome="passed")
                       for phase in ("setup", "call", "teardown")), _row("finish", "gw11"))
    assert (folded["failed"], folded["unfinished"], folded["crashed"]) == ([], [], [["gw0", UI]])
    for word in ("worker crashed", UI, "gw0", "gw11"):
        assert word in folded["note"]


def test_a_node_without_a_verdict_stays_unfinished_and_a_lost_finish_is_no_crash(tmp_path):
    lost = _folded(tmp_path, _row("start", "gw3"))
    assert (lost["unfinished"], lost["crashed"], "note" in lost) == ([["gw3", UI]], [], False)
    same = _folded(tmp_path, _row("start", "gw3"),
                   _row("report", "gw3", phase="call", outcome="passed"))
    assert same["crashed"] == []


def test_a_row_cut_off_mid_write_is_absent_evidence_and_the_whole_rows_count(tmp_path):
    """The plugin appends with no transaction, so a torn row is possible by construction."""
    folded = _folded(tmp_path, _row("report", "gw0", phase="call", outcome="failed"),
                     '{"event": "rep')
    assert folded["failed"] == [UI]


def test_the_ledgers_this_box_still_holds_replay_consistently():
    """Whatever real browser ledgers are left must parse, and `_crash_only` must agree with what
    was parsed. None is required: the evidence rotates."""
    gate = load_gate()
    for path in gate.DEFAULT_EVIDENCE.glob("*-ui.progress.jsonl"):
        folded = gate._progress(path)
        lists = {key: folded[key] for key in ("failed", "unfinished", "crashed")}
        assert gate._crash_only(stage("ui", exit_code=1, **lists)) == bool(
            lists["crashed"] and not lists["failed"] and not lists["unfinished"]), path.name


# ---- the calls and the poll --------------------------------------------------------------

@pytest.mark.parametrize("argv", [
    ("nonsense",),
    ("status",),
    ("status", "--stamp", "x", "--from", "nope"),
    ("status", "--stamp", "x", "--wait", "-5"),
    ("quality", "--wait", "30"),
    ("quality", "--detach"),
], ids=" ".join)
def test_a_call_that_cannot_be_honoured_exits_3(argv):
    """Never 2, which `status` uses for "still running", and never ignored: a flag accepted and
    not honoured is worse than one refused."""
    gate, spawned = load_gate(), []
    gate._spawn_detached = lambda *a, **k: spawned.append(a)
    assert run_main(gate, str(CHECKOUT), *argv) == 3
    assert spawned == []


def test_a_detached_tests_call_spawns_its_mode_and_arguments_and_is_unfinished():
    gate, spawned = load_gate(), []
    gate._spawn_detached = lambda *a, **k: (spawned.append(k), "STAMP")[1]
    assert run_main(gate, str(CHECKOUT), "tests", "--detach", "-q") == 2
    assert [(call["mode"], list(call["args"])) for call in spawned] == [("tests", ["-q"])]


@pytest.mark.parametrize(("verdict", "wait", "code"), [
    (None, None, 2), ("green", 600, 0), ("red", 600, 1),
], ids=["a bare poll", "green", "red"])
def test_a_poll_answers_at_once_when_it_can(gate_evidence, verdict, wait, code):
    if verdict:
        (gate_evidence / "s.result.json").write_text(
            json.dumps({"verdict": verdict, "stamp": "s", "stages": []}))
    started = time.monotonic()
    assert load_gate()._status(gate_evidence, "s", **({"wait": wait} if wait else {})) == code
    assert time.monotonic() - started < 1.0


def test_a_wait_that_elapses_is_unfinished_and_neither_green_nor_red(gate_evidence):
    gate = load_gate()
    gate._WAIT_POLL_S = 0.02
    started = time.monotonic()
    assert gate._status(gate_evidence, "s", wait=0.2) == 2
    assert time.monotonic() - started >= 0.2


def test_status_names_the_stage_a_blocked_gate_is_in(gate_evidence, capsys):
    """`fast` has finished and `ui` has STARTED, but its log is empty: `flock` has not let pytest
    begin. Naming the last COMPLETED stage makes a blocked gate read as a running one."""
    finished = json.dumps({"event": "finish", "nodeid": "tests/test_x.py::t"}) + "\n"
    (gate_evidence / "7-release-fast.progress.jsonl").write_text(finished * 3)
    (gate_evidence / "7-release-fast.log").write_text("3 passed\n")
    waiting = gate_evidence / "7-release-ui.log"
    waiting.write_text("")
    later = time.time() + 2
    os.utime(waiting, (later, later))
    assert load_gate()._status(gate_evidence, "7-release") == 2
    report = json.loads(capsys.readouterr().out)
    assert report["stage"] == "ui"
    assert "lock" in report["blocked"].lower()


def test_status_reads_past_a_row_cut_off_mid_write(gate_evidence, capsys):
    """A poll that raised would read as a red."""
    whole = json.dumps({"event": "finish", "nodeid": "tests/test_x.py::t"}) + "\n"
    (gate_evidence / "77-release-fast.progress.jsonl").write_text(
        whole + '{"event": "fin\n' + '"a bare string"\n' + whole)
    (gate_evidence / "77-release-fast.log").write_text("2 passed\n")
    code = run_main(load_gate(), str(CHECKOUT), "status", "--stamp", "77-release")
    report = json.loads(capsys.readouterr().out)
    assert (code, report["verdict"], report["stage"], report["tests_finished"]) == (
        2, "running", "fast", 2)
