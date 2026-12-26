"""The gates an action passes before it becomes a turn: the workflow's tools allowlist, the
routine's capabilities, the sealed recipe, the grounding of an overwrite, the run-history depth."""



import pytest
import yaml

from helpers import set_capabilities
from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events
from scripted_endpoint import (
    finish,
    util,
    write_file,
)
from scripted_run import TS, library_permission, probe, run_scripted, scripted_server

TOOLED_MD = """---
materialized_from: {slug: test-flow, commit: abc123, version: 1}
tools: [read_file, write_file, ask_user]
---

## Run flow
1. Only read_file / write_file / ask_user are available; do the work and finish.

## Completion criteria
- The instruction is fulfilled within the allowlist.
"""


def _configure(d, **over) -> None:
    """Write `over` into the routine's own config, as its owner would."""
    path = d / "routine.yaml"
    path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()), **over}))


def test_a_kind_outside_the_workflows_tools_is_refused_and_told_what_is_allowed(make_routine, scripted):
    """A `tools:` frontmatter allowlist rejects other kinds inside the schema-retry cycle —
    the model is told which kinds ARE allowed and the run continues on a permitted action."""
    d, ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        util("websearch"),                       # util is NOT in the allowlist
        probe(),                                 # write_file is
        finish(summary="stayed inside the allowlist"),
    ], slug="tooled", workflow_md=TOOLED_MD)
    assert status == "ok"
    errs = [e for e in events if e["type"] == "error"]
    assert len(errs) == 1 and errs[0]["payload"]["where"] == "schema"
    assert "not available" in errs[0]["payload"]["message"]
    retry = ep.calls[1]["messages"][-1]["content"]
    for kind in ("ask_user", "finish", "read_file", "write_file"):
        assert kind in retry                     # the model is told what it MAY use
    assert (d / "state" / "probe.txt").exists()  # the permitted action then executed
    # no observation was recorded for the disallowed attempt — it never became a turn
    obs_kinds = [e["payload"]["kind"] for e in events if e["type"] == "observation"]
    assert "util" not in obs_kinds


def test_a_reserved_util_needs_its_permission(make_routine, scripted):
    """A util named in a library permission's requires: is reserved — rejected while the
    capability is off, dispatched normally once the routine has it switched on."""
    d = make_routine(slug="gated")
    server = scripted_server(d)
    library_permission(server, "messaging-discord", "requires:\n  utils: [discord]")
    scripted([
        util("discord", ["send", "hi"]),          # messaging-discord not active → denied
        probe(),
        finish(),
    ])
    status, run_dir = run_routine(d, server, run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    errs = [e for e in events if e["type"] == "error"]
    assert len(errs) == 1 and "messaging-discord" in errs[0]["payload"]["message"]
    assert not any(e["type"] == "observation" and e["payload"].get("name") == "discord"
                   for e in events)

    # with the capability ENABLED the same call passes the gate and reaches the executor
    d2 = make_routine(slug="gated2")
    _configure(d2, permissions=["messaging-discord"])
    server2 = scripted_server(d2)
    library_permission(server2, "messaging-discord", "requires:\n  utils: [discord]")
    set_capabilities(d2, utils=["discord"])
    scripted([util("discord", ["send", "hi"]), finish()])
    status2, run_dir2 = run_routine(d2, server2, run_ts=TS)
    events2, _ = read_events(run_dir2 / "transcript.jsonl")
    assert status2 == "ok"
    obs = next(e for e in events2 if e["type"] == "observation")
    assert obs["payload"]["kind"] == "util" and obs["payload"].get("missing") is True


def test_a_retired_kind_is_refused_and_teaches_the_capability(make_routine, scripted):
    """A recipe still saying `llm` is told which util carries that capability now."""
    _d, ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        {"say": "Scoped call.", "kind": "llm", "prompt": "Summarize: hello world"},
        util("list", say="The correction's route; the refusal cost its own turn."), finish()])
    assert status == "ok"
    retry = "\n".join(m.get("content") or "" for call in ep.calls for m in call["messages"])
    assert "RETIRED" in retry and "util" in retry, retry[-600:]
    assert not [e for e in events if e["type"] == "observation"
                and (e.get("payload") or {}).get("kind") == "llm"], "it reached a handler"


REWRITE = write_file("stages/collect.md", content="rewritten")
EDIT = {"say": "s", "kind": "edit_file", "path": "main.md", "anchor": "Run flow",
        "replacement": "Hacked"}


@pytest.mark.parametrize(("action", "covered"), [
    pytest.param(REWRITE, False, id="write"), pytest.param(EDIT, False, id="edit"),
    pytest.param(REWRITE, True, id="write-under-a-root-over-the-own-dir"),
])
def test_a_run_may_not_reword_its_own_recipe(make_routine, scripted, action, covered):
    """Refused inside the schema-retry cycle, naming the permission that would allow it. A write
    root covering the routine's own directory is a different decision and unlocks nothing."""
    d = make_routine(slug="frozen")
    if covered:
        _configure(d, fs_write_roots=[str(d.parent)])
    scripted([action, probe(), finish()])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    [err] = [e["payload"] for e in events if e["type"] == "error"]
    assert err["where"] == "schema" and "recipe-authoring" in err["message"]
    assert not (d / "stages" / "collect.md").exists()
    assert "Hacked" not in (d / "main.md").read_text()


def test_the_recipe_authoring_capability_lets_a_run_reword_its_recipe(make_routine, scripted):
    d = make_routine(slug="author")
    server = scripted_server(d)
    set_capabilities(d, actions=["write_recipe"])
    scripted([REWRITE, finish()])
    assert run_routine(d, server, run_ts=TS)[0] == "ok"
    assert (d / "stages" / "collect.md").read_text() == "rewritten"


def test_an_overwrite_outside_the_own_dir_needs_a_read_first(make_routine, scripted, tmp_path):
    """write_file REPLACES wholesale: overwriting an existing file outside the routine's
    own dir is rejected until this run has seen it — then the same write lands. Creating
    a new file and rewriting files in the OWN dir need no grounding."""
    project = tmp_path / "project"
    project.mkdir()
    (project / "config.ini").write_text("keep = me\n", encoding="utf-8")
    d = make_routine(slug="grounded")
    _configure(d, fs_write_roots=[str(project)], fs_read_roots=[str(project)])
    target = str(project / "config.ini")
    scripted([
        write_file(target, content="clobbered"),                  # unread → rejected
        write_file("state/notes.md", content="own dir is fine"),  # own dir: no gate
        write_file(str(project / "new.txt"), content="create"),   # new file: no gate
        {"say": "Reading it first.", "kind": "read_file", "path": target},
        write_file(target, content="grounded rewrite"),           # seen → allowed
        finish(),
    ])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"
    assert (project / "config.ini").read_text() == "grounded rewrite"
    assert (project / "new.txt").read_text() == "create"
    assert (d / "state" / "notes.md").read_text() == "own dir is fine"
    obs = [e["payload"] for e in read_events(run_dir / "transcript.jsonl")[0]
           if e["type"] == "observation" and e["payload"].get("kind") == "write_file"]
    assert "never read" in (obs[0].get("error") or "")            # the teaching rejection
    assert all(not o.get("error") for o in obs[1:])


def test_what_a_run_has_read_stays_overwritable_across_a_resume(make_routine, scripted, tmp_path):
    """The grounding set is rebuilt from the replayed transcript: a file read in leg one
    stays overwritable after an interruption — no re-read tax on resume."""
    project = tmp_path / "proj"
    project.mkdir()
    (project / "notes.txt").write_text("original", encoding="utf-8")
    d = make_routine(slug="regrounded")
    _configure(d, fs_write_roots=[str(project)], fs_read_roots=[str(project)])
    target = str(project / "notes.txt")
    scripted([{"say": "Reading.", "kind": "read_file", "path": target},
              finish(summary="leg one done")])
    status1, _ = run_routine(d, scripted_server(d), run_ts=TS)
    assert status1 == "ok"

    scripted([write_file(target, content="leg two rewrite"), finish()])
    status2, _ = run_routine(d, scripted_server(d), run_ts=TS, resume_from=TS)
    assert status2 == "ok"
    assert (project / "notes.txt").read_text() == "leg two rewrite"


def test_runs_older_than_the_last_need_the_run_history_permission(make_routine, scripted):
    """The LAST previous run is readable with no permission at all; anything older needs the
    run-history permission, and the refusal names it."""
    d = make_routine(slug="historian")
    for ts, text in (("20250101-000000", "OLDEST RESULT"), ("20260101-000000", "ANCIENT RESULT")):
        r = d / "runs" / ts
        r.mkdir(parents=True)
        (r / "result.md").write_text(text + "\n")
    scripted([
        {"say": "Peek at the OLDER run.", "kind": "read_file",
         "path": "runs/20250101-000000/result.md"},              # beyond 'last' → denied
        {"say": "Peek at the LAST run.", "kind": "read_file",
         "path": "runs/20260101-000000/result.md"},              # always-on → readable
        finish(),
    ])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    obs = [e for e in events if e["type"] == "observation"]
    assert any("run-history" in str(o["payload"]) for o in obs[:1])   # older: names the raise
    assert any("ANCIENT RESULT" in str(o["payload"]) for o in obs)    # last: content delivered
    assert not any("OLDEST RESULT" in str(o["payload"]) for o in obs)

    d2 = make_routine(slug="historian2")
    old2 = d2 / "runs" / "20260101-000000"
    old2.mkdir(parents=True)
    (old2 / "result.md").write_text("ANCIENT RESULT\n")
    _configure(d2, permissions=["run-history"])
    server2 = scripted_server(d2)
    (server2.permissions_home / "run-history.md").write_text(
        "---\ntags: [a, b, c]\nrequires:\n  runs: last\n---\n"
        "# permission: run-history — read the previous run\nbody\n")
    set_capabilities(d2, runs="last")
    scripted([{"say": "Peek.", "kind": "read_file", "path": "runs/20260101-000000/result.md"},
              finish()])
    status2, run_dir2 = run_routine(d2, server2, run_ts=TS)
    events2, _ = read_events(run_dir2 / "transcript.jsonl")
    assert status2 == "ok"
    obs = next(e for e in events2 if e["type"] == "observation")
    assert "ANCIENT RESULT" in obs["payload"]["content"]


def test_a_revise_marker_unlocks_the_recipe_for_one_leg(make_routine):
    """A revise marker in the run dir grants recipe self-write + the file-edit kinds for THIS
    leg (one-shot, cleared on read); an ordinary run keeps its recipe sealed, and routine.yaml
    stays sealed even under revise (config is never recipe)."""
    from rsched.config import load_routine
    from rsched.engine.budgets.ledger import Budgets
    from rsched.engine.loop.loop import EngineLoop
    from rsched.engine.loop.run_context import RunContext
    from rsched.runs.revise import REVISE_MARKER, write_revise_marker
    from rsched.runs.transcript import Transcript

    d = make_routine(slug="rv")
    server = scripted_server(d)
    run_dir = d / "runs" / TS
    run_dir.mkdir(parents=True)
    cfg, _ = load_routine(d)

    def build(allowed_tools=None):
        ctx = RunContext(routine=cfg, server=server, registry=None, run_ts=TS, run_dir=run_dir,
                         transcript=Transcript(run_dir / "transcript.jsonl"),
                         budgets=Budgets.from_config(cfg.budgets))
        return EngineLoop(ctx, "## Run flow", "instr", allowed_tools=allowed_tools)

    assert build().grants.recipe_unlocked is False                    # ordinary run: sealed

    write_revise_marker(run_dir, "trim the report stage")
    loop = build(allowed_tools=["read_file"])   # a workflow tools: list that omits write/edit
    assert loop.grants.recipe_unlocked is True                        # recipe self-write granted
    assert {"read_file", "write_file", "edit_file"} <= loop.allowed_tools   # kinds widened
    assert loop.grants.deny(
        {"kind": "edit_file", "path": "stages/report.md", "old": "a", "new": "b"}) is None
    assert not (run_dir / REVISE_MARKER).exists()                     # one-shot: cleared on read
    assert loop.grants.deny(
        {"kind": "write_file", "path": "routine.yaml", "content": "x"}) is not None  # config sealed
