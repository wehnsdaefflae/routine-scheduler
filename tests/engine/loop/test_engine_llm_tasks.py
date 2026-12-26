"""End-to-end: a scripted engine run records each orchestrator turn out-of-band, to an
installed sink and (with a FileSink) to the runs/<ts>/llm-tasks.jsonl sidecar the daemon tails.
Each record names its turn."""

from __future__ import annotations

import json

import pytest

from rsched.endpoints.instrument import FileSink, set_sink
from rsched.engine.loop.runtime import run_routine
from scripted_endpoint import finish
from scripted_run import TS, probe, run_scripted, scripted_server

pytestmark = pytest.mark.usefixtures("reset_llm_sink")


class CapSink:
    def __init__(self):
        self.records: list[dict] = []

    def record(self, rec):
        self.records.append(rec)


def test_each_turn_is_recorded(make_routine, scripted):
    cap = CapSink()
    set_sink(cap)
    _, _ep, status, _run_dir, _events = run_scripted(make_routine, scripted, [probe(), finish()])
    assert status == "ok"

    started = [r for r in cap.records if r["phase"] == "started"]
    finished = [r for r in cap.records if r["phase"] == "finished"]
    purposes = [r["purpose"] for r in started]
    assert "turn 1" in purposes and "turn 2" in purposes     # one call per turn, labeled
    # a refusal is prose, so a reply carrying a JSON object buys no classification call
    turns = [r for r in started if r["kind"] == "turn"]
    assert len(turns) >= 2 and all(r["endpoint"] == "scripted" for r in turns)
    assert not any("refusal" in r["purpose"] for r in started)
    assert len(finished) == len(started) >= 2
    assert all("usage" in r for r in finished)                # finished carries the token usage



def test_run_writes_the_sidecar_file(make_routine, scripted):
    d = make_routine(slug="sidecar")
    set_sink(FileSink(d / "runs" / TS / "llm-tasks.jsonl"))   # the real file the daemon tails
    scripted([probe(), finish()])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"

    recs = [json.loads(x) for x in (run_dir / "llm-tasks.jsonl").read_text().splitlines()]
    assert recs and any(r["phase"] == "started" and r["kind"] == "turn" for r in recs)
    assert all({"id", "phase", "endpoint", "model", "purpose"} <= set(r) for r in recs)
