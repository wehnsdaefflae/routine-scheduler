"""The per-run task/process/friction classifier (engine/overhead.py): every landed action in one
bucket, read from the transcript as the engine writes it — plain or rotated — so the same
function measures a live run and a kept one."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from rsched.engine import overhead
from rsched.engine.overhead import FRICTION, PROCESS, TASK, classify

ROOT = "/home/mark/routines/r"


def _act(kind: str, **fields) -> dict:
    return {"say": "x", "kind": kind, **fields}


def test_an_action_taken_by_rule_is_its_own_bucket():
    """D331, the operator's answer to R3992: the finish, the outcome script and a read of the
    run's own stage module are a FIXED cost no recipe revision can remove, so they are `by_rule`
    and not `process`. Counting them as removable gave the share a floor that ROSE as a routine
    got shorter — library-sync, median 10.5 turns, flagged at 30% where those two alone are a
    fifth of the run before any work happens.
    """
    assert classify(_act("finish", status="ok"), None, ROOT) == overhead.BY_RULE
    assert classify(_act("script", name="outcome"), {"exit": 0}, ROOT) == overhead.BY_RULE
    assert classify(_act("read_file", path="stages/build.md"), None, ROOT) == overhead.BY_RULE
    assert classify(_act("read_file", path="main.md"), None, ROOT) == overhead.BY_RULE


def test_by_rule_does_not_swallow_the_discretionary_bookkeeping_beside_it():
    """The exclusion has to be narrow or the metric stops measuring anything. A plan read, a
    memory write and a ledger edit are the run's OWN choices about its records — exactly what
    the event asks the reader to look at — so they stay `process`, and another script stays the
    task's.
    """
    assert classify(_act("read_file", path="state/plan.md"), None, ROOT) == PROCESS
    assert classify(_act("memory_write", name="n"), None, ROOT) == PROCESS
    assert classify(_act("edit_file", path=f"{ROOT}/LEDGER.md"), None, ROOT) == PROCESS
    assert classify(_act("script", name="queue"), {"exit": 0}, ROOT) == TASK
    # a FAILED outcome call is friction, which outranks every bucket: the run paid for it
    assert classify(_act("script", name="outcome"), {"exit": 1}, ROOT) == FRICTION


def test_by_rule_is_counted_in_the_denominator_and_not_in_the_numerator():
    """The whole shape of D331 in one assertion. Keeping `by_rule` in the TOTAL is what lets the
    share still read the run's length; keeping it out of the numerator is what stops it charging
    the run for actions it could not have skipped. Dropping the actions instead would have made
    a 4-action run of nothing but rule-work read 0.0 over a denominator of 0.
    """
    events = [{"type": "header", "run_id": "r:20261208-140001"},
              {"type": "assistant_action", "payload": _act("finish", status="ok")},
              {"type": "observation", "payload": {"exit": 0}},
              {"type": "assistant_action", "payload": _act("memory_write", name="n")},
              {"type": "observation", "payload": {"exit": 0}},
              {"type": "assistant_action", "payload": _act("read_file", path="/srv/data/d.csv")},
              {"type": "observation", "payload": {"exit": 0}}]
    got = overhead.from_events(events, ROOT)
    assert got[overhead.BY_RULE] == 1
    assert got[PROCESS] == 1 and got[TASK] == 1
    assert got["process_share"] == 0.333        # 1 process of 3 counted, not 2 of 3


@pytest.mark.parametrize(("action", "bucket"), [
    # the run working on itself, by kind
    (_act("memory_write", name="n"), PROCESS),
    (_act("memory_read", name="n"), PROCESS),
    (_act("read_rule", slug="web-research"), PROCESS),
    (_act("goal", verb="set"), PROCESS),
    (_act("job", verb="checkpoint"), PROCESS),
    # its recipe — the routine's own, and a JOB's inside its workspace. A read of its OWN
    # stages/main.md is `by_rule` since D331: the recipe ORDERS that read, so no revision of it
    # could remove the action, and charging it gave the share a floor that rose as a routine
    # got shorter. A job's stage module stays PROCESS — that workspace is the run's own work.
    (_act("read_file", paths=["stages/orient.md", "main.md"]), overhead.BY_RULE),
    (_act("read_file", path="tasks/ards/stages/send.md"), PROCESS),
    (_act("edit_file", path=f"{ROOT}/LEDGER.md"), PROCESS),
    (_act("write_file", path="state/phase.json"), PROCESS),
    (_act("read_file", path="state/backlog.md"), PROCESS),
    (_act("write_file", path="state/mail-log.jsonl"), PROCESS),
    # product data under state/ is the task's when a file action touches it
    (_act("write_file", path="state/page_payload.json"), TASK),
    (_act("read_file", paths=["stages/orient.md", "state/shows.json"]), TASK),
    (_act("write_file", path="artifacts/report.html"), TASK),
    # outside the own dir only a file NAMED as the run's record is process
    (_act("edit_file", path="/srv/project/journal/WORKLOG.md"), PROCESS),
    (_act("edit_file", path="/srv/project/CHANGELOG.md"), TASK),
    # a record is NAMED by a whole word, never a substring: "journalhub" is a publisher
    (_act("write_file", path="state/draft-5484-journalhub-s1.txt"), TASK),
    (_act("script", name="outbox", args=["draft", "state/draft-journalhub-s1.txt"]), TASK),
    (_act("edit_file", path="/srv/project/src/rsched/runledger.py"), TASK),
    (_act("read_file", path="state/reviewLedger.json"), PROCESS),
    (_act("read_file", path="state/ledgers/2026.md"), PROCESS),
    (_act("read_file", path="state/run.log"), PROCESS),
    (_act("read_file", path="/srv/project/src/app.py"), TASK),
    # calls, conservatively
    # D331: by_rule, not process — no recipe revision can remove the outcome call
    (_act("script", name="outcome", args=["--json"]), overhead.BY_RULE),
    (_act("script", name="project_run", args=["bin/ledger.py", "set", "asks", "x=1"]), PROCESS),
    (_act("script", name="build", args=["state/page.json"]), TASK),
    (_act("util", name="code-search", args=["^##", "state/backlog.md"]), PROCESS),
    (_act("util", name="mail", args=["list", "--json"]), TASK),
    (_act("shell", command="cat state/phase.json; head -5 LEDGER.md"), PROCESS),
    (_act("shell", command="python3 -c \"import json; d=json.load(open('state/shows.json'))\""),
     PROCESS),                                # the one-off over nothing but its own state
    (_act("shell", command="cat state/shows.json /srv/videos/list.txt"), TASK),
    (_act("shell", command="pytest -q"), TASK),
    # a report or a question may BE the product: never process by default
    (_act("report", title="t"), TASK),
    (_act("ask_user", question="q"), TASK),
    (_act("finish", status="ok"), overhead.BY_RULE),        # D331: required of every run
])
def test_each_landed_action_lands_in_one_bucket(action, bucket):
    assert classify(action, {"kind": action["kind"]}, ROOT) == bucket


@pytest.mark.parametrize("obs", [
    {"kind": "reminder_hold"},                                 # held, not executed
    {"kind": "finish", "rejected": True},                      # a deferred finish
    {"kind": "memory_write", "error": "notes are capped at 100"},
    {"kind": "script", "exit": 2},                             # a tool call that failed
])
def test_friction_wins_whatever_the_action_was_aimed_at(obs):
    kind = "memory_write" if obs["kind"] == "reminder_hold" else obs["kind"]
    assert classify(_act(kind, name="outcome"), obs, ROOT) == FRICTION


def test_a_shell_that_exits_non_zero_is_grep_saying_no_match():
    assert classify(_act("shell", command="grep x /srv/a.txt"), {"exit": 1}, ROOT) == TASK


def _events() -> list[dict]:
    def action(kind, **f):
        return {"type": "assistant_action", "payload": _act(kind, **f)}

    def obs(kind, **f):
        return {"type": "observation", "payload": {"kind": kind, **f}}

    return [
        {"type": "header", "run_id": "r:1"},
        action("read_file", path="stages/a.md"), obs("read_file"),
        action("util", name="mail", args=["send"]), obs("util", exit=0),
        action("util", name="web", args=["get"]), obs("util", exit=0,
                                                      not_executed=[{"line": "x"}]),
        {"type": "error", "payload": {"where": "schema", "attempt": 1}},
        action("write_file", path="out.html"), obs("write_file"),
        action("finish", status="ok"),            # the finish leaves no observation
    ]


def test_a_run_counts_schema_rejections_and_unexecuted_chain_elements_as_friction():
    got = overhead.from_events(_events(), ROOT)
    # D331: the fixture's stage read and its finish are `by_rule` — COUNTED (the denominator is
    # still 7) and not CHARGED, so the share is 2/7 where it was 4/7. The two friction actions
    # are what is left in the numerator, which is the point: friction is never by rule.
    assert got == {"task": 3, "process": 0, "friction": 2, "by_rule": 2,
                   "process_share": round(2 / 7, 3)}


def test_the_current_runs_children_work_is_its_task():
    """A child's work product is the task's delegated work, whatever it is called — under this
    run's own `runs/<ts>/sub/` or handed back into `artifacts/from-sub-…`; a PAST run's tree is
    still the routine's history."""
    def read(path):
        return [{"type": "assistant_action", "payload": _act("read_file", path=path)},
                {"type": "observation", "payload": {"kind": "read_file"}}]

    events = [{"type": "header", "run_id": "r:20261117-102422"},
              *read("runs/20261117-102422/sub/6/artifacts/coverage-page-08.txt"),
              *read(f"{ROOT}/runs/20261117-102422/sub/1/transcript.jsonl"),
              *read("artifacts/from-sub-7/ledger-review.md"),
              *read("runs/20261110-092748/result.md")]
    assert overhead.from_events(events, ROOT) == {
        "task": 3, "process": 1, "friction": 0, "by_rule": 0, "process_share": 0.25}
    assert classify(_act("read_file", path="runs/20261117-102422/sub/6/x.txt"), None, ROOT) \
        == PROCESS                                          # no run named: its history


def test_a_run_with_no_landed_action_is_unknown_not_zero(tmp_path):
    assert overhead.from_events([{"type": "header"}], ROOT) is None
    assert overhead.of_run(tmp_path / "gone", ROOT) is None


@pytest.mark.parametrize("rotated", [False, True])
def test_a_kept_transcript_reads_the_same_plain_or_rotated(tmp_path: Path, rotated):
    body = "".join(json.dumps(e) + "\n" for e in _events()).encode()
    if rotated:
        with gzip.open(tmp_path / "transcript.jsonl.gz", "wb") as fh:
            fh.write(body)
    else:
        (tmp_path / "transcript.jsonl").write_bytes(body + b'{"torn')
    assert overhead.of_run(tmp_path, ROOT)["process_share"] == round(2 / 7, 3)


def test_the_bar_sits_in_the_measured_gap():
    """The calibration (docs/run-analytics.md): highest healthy median 0.263, the lowest flagged
    0.277 — a bar outside that gap would re-label a routine the measurement already judged."""
    assert 0.263 < overhead.THRESHOLD <= 0.277
    assert overhead.MIN_RUNS <= overhead.WINDOW
