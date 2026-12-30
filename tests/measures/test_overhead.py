"""What each action of a run went to: the task, the routine's own process, harness friction, or a
step taken by rule. Read from the transcript as the engine writes it, plain or rotated, so one
function measures a live run and a kept one; a routine's scripts read the same counts."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from rsched import api
from rsched.measures import overhead
from rsched.measures.overhead import FRICTION, PROCESS, TASK, classify
from rsched.measures.overhead_reading import BY_RULE
from rsched.runs.transcript import INFORMATIONAL

ROOT = "/home/operator/routines/r"


def _act(kind: str, **fields) -> dict:
    return {"say": "x", "kind": kind, **fields}


def test_a_step_taken_by_rule_is_counted_in_the_total_and_not_charged():
    """In the total the share still reads the run's length; out of the numerator it does not charge
    the run for actions no recipe revision could remove."""
    events = [{"type": "header", "run_id": "r:20261208-140001"},
              {"type": "assistant_action", "payload": _act("finish", status="ok")},
              {"type": "observation", "payload": {"exit": 0}},
              {"type": "assistant_action", "payload": _act("memory_write", name="n")},
              {"type": "observation", "payload": {"exit": 0}},
              {"type": "assistant_action", "payload": _act("read_file", path="/srv/data/d.csv")},
              {"type": "observation", "payload": {"exit": 0}}]
    got = overhead.from_events(events, ROOT)
    assert got[BY_RULE] == 1
    assert got[PROCESS] == 1 and got[TASK] == 1
    assert got["process_share"] == 0.333        # 1 process of 3 counted, not 2 of 3


@pytest.mark.parametrize(("action", "bucket"), [
    # the run working on itself, by kind
    (_act("memory_write", name="n"), PROCESS),
    (_act("memory_read", name="n"), PROCESS),
    (_act("read_rule", slug="web-research"), PROCESS),
    (_act("goal", verb="set"), PROCESS),
    (_act("job", verb="checkpoint"), PROCESS),
    # its recipe: a read of its OWN is by rule, since the recipe ORDERS it and no revision could
    # remove it; a JOB's inside its workspace is the run's own bookkeeping
    (_act("read_file", path="main.md"), BY_RULE),
    (_act("read_file", path="stages/build.md"), BY_RULE),
    (_act("read_file", paths=["stages/orient.md", "main.md"]), BY_RULE),
    (_act("read_file", path="tasks/acme/stages/send.md"), PROCESS),
    (_act("edit_file", path=f"{ROOT}/LEDGER.md"), PROCESS),
    (_act("read_file", path="state/plan.md"), PROCESS),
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
    (_act("script", name="outcome", args=["--json"]), BY_RULE),
    (_act("script", name="outcome"), BY_RULE),
    (_act("script", name="queue"), TASK),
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
    (_act("finish", status="ok"), BY_RULE),
])
def test_each_landed_action_lands_in_one_bucket(action, bucket):
    """One bucket per action, by its kind and by what its paths name."""
    assert classify(action, {"kind": action["kind"]}, ROOT) == bucket


@pytest.mark.parametrize("obs", [
    {"kind": "reminder_hold"},                                 # held, not executed
    {"kind": "finish", "rejected": True},                      # a deferred finish
    {"kind": "memory_write", "error": "notes are capped at 100"},
    {"kind": "script", "exit": 2},                             # a tool call that failed
])
def test_friction_wins_whatever_the_action_was_aimed_at(obs):
    """An action that did not land is friction, even one that would have been process."""
    kind = "memory_write" if obs["kind"] == "reminder_hold" else obs["kind"]
    assert classify(_act(kind, name="outcome"), obs, ROOT) == FRICTION


def test_a_shell_that_exits_non_zero_is_grep_saying_no_match():
    """A `shell` exit code is an answer, not a failure of the harness."""
    assert classify(_act("shell", command="grep x /srv/a.txt"), {"exit": 1}, ROOT) == TASK


def test_a_declared_informational_exit_is_the_call_doing_what_it_was_asked():
    """The share reads a call's OUTCOME, not its exit code. A routine whose own tooling answers
    in exit codes — a gate armed `--detach`, a poll that says "still running" — would otherwise
    read as harness friction every time it SUCCEEDS."""
    act = _act("script", name="gate", args=["release", "--detach"])
    charged = {"kind": "script", "exit": 2}
    spared = {"kind": "script", "exit": 2, INFORMATIONAL: True}
    assert classify(act, charged, ROOT) == FRICTION
    assert classify(act, spared, ROOT) == TASK


def test_a_declared_exit_on_a_process_call_is_still_process_not_task():
    """Sparing it restores the bucket the action was AIMED at — it does not launder a
    bookkeeping call into the task's column."""
    act = _act("script", name="ledger", args=["state/backlog.md"])
    assert classify(act, {"kind": "script", "exit": 2}, ROOT) == FRICTION
    assert classify(act, {"kind": "script", "exit": 2, INFORMATIONAL: True}, ROOT) == PROCESS


def test_the_mark_never_spares_a_failure_beside_the_exit():
    """It is stamped only when the declared code was the ONE thing wrong (the engine's own rule,
    engine/observations/outcome.py). A reader here trusts the mark and nothing else."""
    act = _act("util", name="probe", args=["/srv/data/d.csv"])
    assert classify(act, {"kind": "util", "error": "boom"}, ROOT) == FRICTION
    assert classify(act, {"kind": "util", "exit": 0, "rejected": True}, ROOT) == FRICTION


def test_an_unmarked_non_zero_exit_keeps_counting():
    """Fails closed: a row written before the mark existed, or a tool that declares nothing,
    reads exactly as it did before."""
    act = _act("script", name="sync", args=["/srv/data/d.csv"])
    assert classify(act, {"kind": "script", "exit": 2}, ROOT) == FRICTION
    assert classify(act, {"kind": "script", "exit": 2, INFORMATIONAL: False}, ROOT) == FRICTION


def test_a_runs_share_falls_when_its_own_tooling_answers_in_exit_codes():
    """The measured consequence, end to end: the same three calls, declared and undeclared."""
    def events(mark: bool) -> list[dict]:
        obs = {"kind": "script", "exit": 2, **({INFORMATIONAL: True} if mark else {})}
        out: list[dict] = [{"type": "header", "run_id": "r:20261230-140000"}]
        for _ in range(3):
            out += [{"type": "assistant_action",
                     "payload": _act("script", name="gate", args=["release", "--detach"])},
                    {"type": "observation", "payload": dict(obs)}]
        out += [{"type": "assistant_action", "payload": _act("write_file", path="out.html")},
                {"type": "observation", "payload": {"kind": "write_file", "exit": 0}}]
        return out

    charged = overhead.from_events(events(False), ROOT)
    spared = overhead.from_events(events(True), ROOT)
    assert charged[FRICTION] == 3 and charged["process_share"] == 0.75
    assert spared[FRICTION] == 0 and spared[TASK] == 4 and spared["process_share"] == 0.0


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
    """A rejected reply and a chained action that never ran each cost the run something and moved
    nothing."""
    got = overhead.from_events(_events(), ROOT)
    # the stage read and the finish are by rule: counted in the seven, charged to nobody
    assert got == {"task": 3, "process": 0, "friction": 2, "by_rule": 2,
                   "process_share": round(2 / 7, 3)}


def test_the_current_runs_children_work_is_its_task():
    """A child's product is the task's delegated work, whatever it is called, in this run's `sub/`
    or handed back into `artifacts/`; a past run's tree is the routine's history."""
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


INNER = 'grep -n "Leftovers" state/shows.json'

FETCH = "python3 scripts/fetch_episodes.py --feed https://example.invalid/rss"


@pytest.mark.parametrize(("command", "bucket"), [
    (INNER, PROCESS), (f"cd {ROOT} && {INNER}", PROCESS), (f"cd {ROOT}/ && {INNER}", PROCESS),
    (f"cd {ROOT} && {FETCH}", TASK),
    ("wc -l state/plan.md", PROCESS),
    (f"cd {ROOT}/state && cat plan.md", PROCESS),            # its own file, named from inside
    (f"grep -rn Leftovers {ROOT} state/plan.md", PROCESS),     # the own dir named decides nothing
    # elsewhere `state/plan.md` is THAT directory's file: the prefix is the base of the token
    ("cd /tmp/work && wc -l state/plan.md", TASK),
    ("cd /home/operator/routines/folder-tidy && cat state/plan.md", TASK),
])
def test_where_a_command_runs_is_the_base_of_its_paths_and_not_one_of_them(command, bucket):
    """`cd <own dir> && x` does what `x` does, so shell style alone must not move a run's share."""
    assert classify(_act("shell", command=command), {"exit": 0}, ROOT) == bucket


def test_a_run_with_no_landed_action_is_unknown_not_zero(tmp_path):
    """No transcript and no action are both no reading: a zero would be the best share there is."""
    assert overhead.from_events([{"type": "header"}], ROOT) is None
    assert overhead.of_run(tmp_path / "gone", ROOT) is None


@pytest.mark.parametrize("rotated", [False, True])
def test_a_kept_transcript_reads_the_same_plain_or_rotated(tmp_path: Path, rotated):
    """Rotation compresses a transcript and a crash tears its last line; neither moves the share."""
    body = "".join(json.dumps(e) + "\n" for e in _events()).encode()
    if rotated:
        with gzip.open(tmp_path / "transcript.jsonl.gz", "wb") as fh:
            fh.write(body)
    else:
        (tmp_path / "transcript.jsonl").write_bytes(body + b'{"torn')
    assert overhead.of_run(tmp_path, ROOT)["process_share"] == round(2 / 7, 3)


def test_a_routines_script_reads_the_counts_the_engine_recorded(tmp_path: Path):
    """`api.run_overhead` is what routine scripts judge their own runs by: every bucket under its
    name, the share taken over all four, and the bar served beside it."""
    lines = [{"type": "header", "run_id": "r:1"}]
    for kind, fields, seen in (("read_file", {"path": "stages/a.md"}, {}),
                               ("memory_read", {"name": "n"}, {}),
                               ("util", {"name": "web", "args": ["get"]}, {"exit": 0}),
                               ("write_file", {"path": "out.html"}, {}),
                               ("script", {"name": "sync"}, {"exit": 2})):
        lines += [{"type": "assistant_action", "payload": _act(kind, **fields)},
                  {"type": "observation", "payload": {"kind": kind, **seen}}]
    run = tmp_path / "runs" / "1"
    run.mkdir(parents=True)
    (run / "transcript.jsonl").write_text("".join(json.dumps(e) + "\n" for e in lines),
                                          encoding="utf-8")
    assert api.run_overhead(run, tmp_path) == {
        "task": 2, "process": 1, "friction": 1, "by_rule": 1, "process_share": 0.4}
    assert api.OVERHEAD_THRESHOLD == 0.27
