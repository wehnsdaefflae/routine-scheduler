"""What the end of a run leaves in the instance's streams: the health event its outcome earns, the
usage row per run and per child, and the cost-trend flag."""

import json

import pytest

from helpers import health_events
from rsched.endpoints.base import EndpointError
from rsched.engine.loop.runtime import run_routine
from scripted_endpoint import (
    finish,
    spawn,
    wait_,
    write_file,
)
from scripted_run import PARENT, TS, probe, run_scripted, scripted_server


def test_endpoint_error_fails_run(make_routine, scripted):
    _d, _ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        EndpointError("boom 401", auth=True),
    ], slug="eperr")
    assert status == "failed"
    err = next(e for e in events if e["type"] == "error")
    assert err["payload"]["where"] == "endpoint"
    assert "~/.credentials/" in events[-1]["payload"]["summary"]


def test_every_run_and_every_child_appends_one_usage_row(make_routine, scripted):
    """One line per finished run and per finished child in .control/workflow-usage.jsonl, carrying
    the fields the spend series and the per-recipe comparisons read."""
    d, _ep, status, _run_dir, _events = run_scripted(make_routine, scripted, [
        (PARENT, spawn("CHILD-B: do the small thing.", label="c1")),
        ("CHILD-B", finish(summary="child done")),
        (PARENT, wait_(all_=True, timeout_s=10)),
        (PARENT, finish()),
    ], slug="usagelog")
    assert status == "ok"
    log = d.parent / ".control" / "workflow-usage.jsonl"
    lines = [json.loads(ln) for ln in log.read_text().splitlines()]
    subs = [ln for ln in lines if ln["depth"] > 0]
    tops = [ln for ln in lines if ln["depth"] == 0 and ln["routine"] == "usagelog"]
    assert subs and subs[0]["run_id"].endswith("#sub1") and subs[0]["status"] == "ok"
    assert tops and tops[0]["workflow"] == "test-flow" and tops[0]["turns"] >= 3
    assert "cost" in tops[0] and "cost" in subs[0]   # the durable spend series needs it
    assert tops[0]["referrals"] == 0 and subs[0]["referrals"] == 0   # the referral audit rides too
    # the compression tally rides too, ALWAYS present: its presence is what marks a record
    # as counted for the Stats tab's per-routine roll-up (an empty tally is a counted zero)
    assert "compression" in tops[0] and "compression" in subs[0]
    # …and the LIBRARY's commit as of the run's end, beside the recipe's. A rule revision
    # reaches every holder at once and moves no recipe version, so a per-recipe health
    # comparison is blind to it; only a depth-0 record carries it (one read per run).
    assert "library_commit" in tops[0]


def test_a_cost_regression_reaches_the_health_stream_at_run_end(make_routine, scripted):
    """A trend flag on the routine's page has to be opened to be seen, so the same evaluation also
    lands in the stream an audit reads."""
    d = make_routine(slug="trender")
    stream = d.parent / ".control" / "workflow-usage.jsonl"
    stream.parent.mkdir(parents=True, exist_ok=True)
    rows = ([{"routine": "trender", "depth": 0, "status": "ok", "turns": 10,
              "volume": 1_000_000}] * 5
            + [{"routine": "trender", "depth": 0, "status": "ok", "turns": 100,
                "volume": 50_000_000}] * 4)
    stream.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    scripted([probe(), finish()])
    status, _run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"
    flagged = health_events(d.parent, event="cost_trend_degraded")
    assert len(flagged) == 1
    assert flagged[0]["routine"] == "trender" and flagged[0]["window"] == 5
    assert flagged[0]["volume_median_before"] == 1_000_000
    assert "ballooned" in flagged[0]["detail"]


@pytest.mark.parametrize(("status", "events"), [
    ("ok", []), ("partial", ["run_partial"]), ("failed", ["run_failed"]),
])
def test_an_authored_ending_files_the_health_event_its_status_earns(make_routine, scripted,
                                                                    status, events):
    """A `partial` the model CHOSE is `run_partial`: filed as an exhausted budget, a fleet whose
    sources were down would read as starved. (The budget-forced ending is
    test_reserved_finish.py's.)"""
    d, _ep, ended, _run_dir, _events = run_scripted(make_routine, scripted, [
        write_file("state/p.txt"), finish(status, "source down; next run retries")])
    assert ended == status
    assert [r["event"] for r in health_events(d.parent)] == events
