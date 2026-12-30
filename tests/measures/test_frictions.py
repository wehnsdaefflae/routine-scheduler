"""What went wrong in a run, by a signature every run of every routine names the same way, counted
from the events the engine already writes. An unreadable transcript is unknown, never a clean run."""

from __future__ import annotations

import gzip
import json
import os

import pytest

from ctx_builders import make_ctx
from rsched.engine.finish import runrecord
from rsched.engine.finish.rungs import RUNG_KEYS
from rsched.measures import frictions, overhead
from rsched.runs.transcript import INFORMATIONAL


def _obs(**payload):
    return {"type": "observation", "payload": payload}


def test_each_failure_the_engine_already_records_gets_its_signature():
    """One signature per kind of failure, with how often it happened."""
    events = [
        {"type": "error", "payload": {"where": "schema", "message": "x"}},
        {"type": "error", "payload": {"where": "schema", "message": "y"}},
        _obs(kind="script", name="sync", exit=1),
        _obs(kind="util", name="gmail", exit=2),
        _obs(kind="edit_file", error="anchor not found in scripts/x.py"),
        _obs(kind="read_file", error="[Errno 2] No such file or directory: 'a'"),
        _obs(kind="memory_write", error="notes are capped at 100"),
        _obs(kind="delete", error="this deletes a path outside the routine's own dir"),
        _obs(kind="finish", rejected=True, accounting=["d2"], message="m"),
        _obs(kind="finish", rejected=True, message="no action at all"),
        {"type": "user_injection", "payload": {"text": "t", "source": "engine",
                                               "budget": "turns"}},
    ]
    assert frictions.from_events(events, RUNG_KEYS) == {
        "budget:turns": 1, "deferral:accounting": 1, "deferral:no_action": 1,
        "edit_miss": 1, "memory_cap": 1, "read_miss": 1, "refused:delete": 1,
        "schema": 2, "script:sync": 1, "util:gmail": 1}


def test_what_names_no_failure_of_the_harness_is_not_a_signature():
    """An empty grep, a held action, a provider's outage and a model's refusal are not the harness
    failing the run."""
    events = [
        _obs(kind="shell", command="grep x", exit=1),            # grep's "no match"
        _obs(kind="script", name="ok", exit=0),
        _obs(kind="reminder_hold", error="held"),
        {"type": "error", "payload": {"where": "endpoint", "message": "HTTP 429"}},
        {"type": "refusal", "payload": {"where": "loop", "message": "declined"}},
        _obs(kind="edit_file", error="the edit would leave scripts/x.json unparseable"),
    ]
    assert frictions.from_events(events, RUNG_KEYS) == {"refused:edit_file": 1}


def test_a_declared_informational_exit_names_no_signature():
    """A tool whose docstring says exit 2 is an answer answered. Naming it would read a working
    tool as a defect of the routine that calls it correctly — and a signature is what a change
    contract promises to address, so a false one asks for a fix nothing is wrong with."""
    events = [
        _obs(kind="script", name="gate", exit=2, **{INFORMATIONAL: True}),
        _obs(kind="util", name="probe", exit=2, **{INFORMATIONAL: True}),
        _obs(kind="script", name="gate", exit=2),               # the same call, undeclared
    ]
    assert frictions.from_events(events, RUNG_KEYS) == {"script:gate": 1}


def test_only_the_final_accounting_counts_and_a_goal_never_recurs():
    """A line judged unmet and then met is met; a goal belongs to one run, so it is no recurring
    signature."""
    events = [
        {"type": "stopping_update", "payload": {"judged": {"d1": "unmet", "d2": "met"}}},
        {"type": "stopping_update", "payload": {"judged": {"d1": "met", "d3": "unmet",
                                                           "b1": "unmet"}}},
    ]
    assert frictions.from_events(events, RUNG_KEYS) == {"unmet:d3": 1}


def test_no_transcript_is_unknown_and_a_rotated_one_reads_the_same(tmp_path):
    """Absent is unknown, compressed reads the same, and an empty transcript is a run where nothing
    went wrong."""
    assert frictions.of_run(tmp_path, RUNG_KEYS) is None
    line = json.dumps({"type": "error", "payload": {"where": "schema"}}).encode()
    (tmp_path / "transcript.jsonl.gz").write_bytes(gzip.compress(line + b"\n{torn"))
    assert frictions.of_run(tmp_path, RUNG_KEYS) == {"schema": 1}
    (tmp_path / "transcript.jsonl").write_bytes(b"")
    assert frictions.of_run(tmp_path, RUNG_KEYS) == {}               # read, and nothing went wrong


def test_a_transcript_that_cannot_be_read_is_unknown_not_a_clean_run(tmp_path):
    """The file is there and refuses to open: recording `{}` would count as a run without
    failures on one side of a change, and an overhead record would be a share nobody took."""
    path = tmp_path / "transcript.jsonl"
    path.write_text(json.dumps({"type": "error", "payload": {"where": "schema"}}) + "\n",
                    encoding="utf-8")
    path.chmod(0)
    if os.access(path, os.R_OK):
        pytest.skip("this user reads every file")
    assert frictions.of_run(tmp_path, RUNG_KEYS) is None
    assert overhead.of_run(tmp_path, tmp_path) is None


def test_a_recorded_deferral_is_named_by_the_gates_own_ladder(tmp_path):
    """The run record HANDS the ladder to the counter: every rung the gate declares must come
    out under its own name, or a deferral silently lands in `no_action`."""
    lines = [json.dumps(_obs(kind="finish", rejected=True, **{key: True})) for key in RUNG_KEYS]
    (tmp_path / "transcript.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    ctx = make_ctx(tmp_path)
    ctx.run_dir = tmp_path
    assert runrecord.quality(ctx)["frictions"] == {f"deferral:{key}": 1 for key in RUNG_KEYS}
