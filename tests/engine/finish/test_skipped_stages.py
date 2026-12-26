"""A run that never entered a stage its recipe DECLARES says so at its finish and in status.json, and
what an earlier leg entered counts."""

from __future__ import annotations

import json

from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events
from scripted_endpoint import finish
from scripted_run import TS, probe, scripted_server


def _with_stages(d, *names: str):
    """Give the routine a stages/ dir AND a main.md that routes through it in order."""
    stages = d / "stages"
    stages.mkdir(exist_ok=True)
    for n in names:
        (stages / f"{n}.md").write_text(f"# Step: {n}\n\nDo the {n} work.\n", encoding="utf-8")
    flow = "\n".join(f"{i}. Read `stages/{n}.md` and follow it."
                     for i, n in enumerate(names, start=1))
    (d / "main.md").write_text(
        f"---\nmaterialized_from: {{slug: test-flow, commit: abc123, version: 1}}\n---\n\n"
        f"## Run flow\n{flow}\n\n## Completion criteria\n- Every stage accounted for.\n",
        encoding="utf-8")
    return stages


def test_a_run_that_skips_a_declared_stage_is_named_at_finish(make_routine, scripted):
    """Three stages declared, one entered, and the run finishes clean."""
    d = make_routine(slug="skipper")
    _with_stages(d, "gather", "analyse", "record")

    scripted([
        {"say": "Reading my first stage.", "kind": "read_file", "path": "stages/gather.md"},
        finish(summary="gathered what there was"),
    ])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"

    events, _ = read_events(run_dir / "transcript.jsonl")
    skipped = [e for e in events if e["type"] == "stages_skipped"]
    assert len(skipped) == 1, "the run entered 1 of 3 declared stages and said nothing"
    payload = skipped[0]["payload"]
    assert payload["skipped"] == ["analyse", "record"]
    assert payload["entered"] == ["gather"]
    assert payload["declared"] == ["gather", "analyse", "record"]


def test_a_run_that_enters_every_declared_stage_is_silent(make_routine, scripted):
    """The other half of the contract: no event when nothing was skipped."""
    d = make_routine(slug="thorough")
    _with_stages(d, "gather", "record")

    scripted([
        {"say": "Stage one.", "kind": "read_file", "path": "stages/gather.md"},
        {"say": "Stage two.", "kind": "read_file", "path": "stages/record.md"},
        finish(summary="worked through both"),
    ])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"

    events, _ = read_events(run_dir / "transcript.jsonl")
    assert not [e for e in events if e["type"] == "stages_skipped"]


def test_a_routine_with_no_stage_modules_is_silent(make_routine, scripted):
    """A recipe that declares no stages cannot skip one — most routines are single-file."""
    d = make_routine(slug="flat")
    scripted([probe(), finish(summary="done")])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"

    events, _ = read_events(run_dir / "transcript.jsonl")
    assert not [e for e in events if e["type"] == "stages_skipped"]


def test_the_skipped_set_reaches_status_json(make_routine, scripted):
    """The dashboard's half: 1-of-3 must be distinguishable from 3-of-3 without reading
    the transcript."""
    d = make_routine(slug="dashy")
    _with_stages(d, "one", "two", "three")

    scripted([
        {"say": "Only the first.", "kind": "read_file", "path": "stages/one.md"},
        finish(summary="stopped early"),
    ])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"

    st = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
    assert st["stages"]["entered"] == ["one"]
    assert st["stages"]["declared"] == ["one", "two", "three"]
    assert st["stages"]["skipped"] == ["two", "three"]


def test_entering_a_stage_twice_counts_once_and_keeps_flow_order(make_routine, scripted):
    """Re-reading a module (a loop back to an earlier stage) is normal and must not make
    the run look like it entered more stages than the recipe declares."""
    d = make_routine(slug="looper")
    _with_stages(d, "alpha", "beta", "gamma")

    scripted([
        {"say": "alpha.", "kind": "read_file", "path": "stages/alpha.md"},
        {"say": "beta.", "kind": "read_file", "path": "stages/beta.md"},
        {"say": "back to alpha.", "kind": "read_file", "path": "stages/alpha.md"},
        finish(summary="looped"),
    ])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"

    events, _ = read_events(run_dir / "transcript.jsonl")
    payload = next(e for e in events if e["type"] == "stages_skipped")["payload"]
    assert payload["entered"] == ["alpha", "beta"]     # deduped, in the recipe's own order
    assert payload["skipped"] == ["gamma"]


def test_a_resumed_leg_remembers_the_stages_earlier_legs_entered(make_routine, scripted):
    """Coverage is a fact about the RUN, not the leg: a stage worked before an interruption is not
    reported as skipped after it, nor is a `met` it earned challenged."""
    d = make_routine(slug="twolegs")
    _with_stages(d, "gather", "record")
    scripted([{"say": "gathering.", "kind": "read_file", "path": "stages/gather.md"},
              finish(summary="leg one")])
    run_routine(d, scripted_server(d), run_ts=TS)

    scripted([{"say": "recording.", "kind": "read_file", "path": "stages/record.md"},
              finish(summary="leg two")])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS, resume_from=TS)
    assert status == "ok"

    st = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
    assert st["stages"]["entered"] == ["gather", "record"]
    assert st["stages"]["skipped"] == []
    events, _ = read_events(run_dir / "transcript.jsonl")
    notices = [e["payload"]["skipped"] for e in events if e["type"] == "stages_skipped"]
    assert notices == [["record"]], "only leg one, which really had not entered `record`"
