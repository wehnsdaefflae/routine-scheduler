"""An ordinary turn: the action a reply carries is executed, its observation reaches the next
prompt, and the turn is stamped into the transcript and the run's status."""



import json

from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events
from scripted_endpoint import (
    finish,
    util,
    write_file,
)
from scripted_run import TS, probe, run_scripted, scripted_server


def test_a_missing_util_is_an_observation_not_an_ending(make_routine, scripted):
    _d, ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        util("nonexistent-util", ["arg"]),      # no such util → missing observation, run continues
        probe(),
        finish(),
    ])
    assert status == "ok"
    obs = [e for e in events if e["type"] == "observation"]
    assert obs[0]["payload"]["missing"] is True and obs[0]["payload"]["name"] == "nonexistent-util"
    assert "does not exist" in ep.calls[1]["messages"][-1]["content"]


def test_a_turn_boundary_delivers_live_messages_and_leaves_queued_freight(make_routine, scripted):
    """A turn boundary delivers only the LIVE set — the live
    run view's channels and a background task's result. Queued freight (a routine-page
    message without a via, a report delivery) written mid-run stays in the inbox for the
    NEXT fresh run's boot instead of interrupting the running one."""
    d = make_routine(slug="inject")

    def action_then_inject():
        atomic_write_json(d / "inbox" / "msg-1.json",
                          {"text": "also mention the moon", "via": "web"})
        atomic_write_json(d / "inbox" / "msg-2.json",
                          {"text": "queued routine-page freight"})
        atomic_write_json(d / "inbox" / "msg-3.json",
                          {"text": "[report] sibling delivery", "via": "report",
                           "report": "R999", "from": "sibling"})
        atomic_write_json(d / "inbox" / "msg-4.json",
                          {"text": "[background task finished] result", "via": "background"})
        return probe()

    ep = scripted([action_then_inject, finish()])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    injected = [e["payload"]["text"] for e in events        # an ENGINE NOTE is not the user
                if e["type"] == "user_injection" and e["payload"].get("source") != "engine"]
    assert "also mention the moon" in injected and not any("freight" in t for t in injected)
    assert any("background task finished" in t for t in injected)   # detached result arrives
    assert not any("sibling delivery" in t for t in injected)       # report does NOT
    assert any("USER MESSAGE (injected mid-run)" in m["content"]
               for m in ep.calls[1]["messages"])
    assert (run_dir / "consumed" / "msg-1.json").exists()
    # the freight is still queued, untouched, for the next fresh run's boot
    assert (d / "inbox" / "msg-2.json").exists()
    assert (d / "inbox" / "msg-3.json").exists()


def test_write_file_accepts_structured_content(make_routine, scripted):
    """A JSON object as `content` is serialized pretty-printed — no escaping gymnastics."""
    d, _ep, status, _run_dir, _events = run_scripted(make_routine, scripted, [
        {"say": "Recording the phase.", "kind": "write_file",
         "path": "state/phase.json", "content": {"phase": "gather-evidence", "n": 2}},
        finish(),
    ])
    assert status == "ok"
    on_disk = json.loads((d / "state" / "phase.json").read_text())
    assert on_disk == {"phase": "gather-evidence", "n": 2}


def test_assistant_actions_carry_the_active_phase(make_routine, scripted):
    """Each assistant_action event is stamped with the phase that was active while it was
    produced — reading a stage module IS the transition (the executor stamps it; no
    recipe bookkeeping) — the phase-graph rail's per-phase instrumentation derives from
    these stamps."""
    d = make_routine(slug="phased")
    (d / "stages").mkdir()
    (d / "stages" / "only.md").write_text("# Step: only\ndo the thing\n", encoding="utf-8")
    scripted([
        {"say": "Entering the stage.", "kind": "read_file", "path": "stages/only.md"},
        probe(),
        finish(),
    ])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"
    events, _ = read_events(run_dir / "transcript.jsonl")
    acts = [e for e in events if e["type"] == "assistant_action"]
    assert "phase" not in acts[0]                  # produced before any stage was entered
    assert acts[1]["phase"] == "only"              # stamped from the read onward
    assert acts[2]["phase"] == "only"


def test_a_handler_that_raises_becomes_an_error_observation(make_routine, scripted,
                                                            monkeypatch):
    """A bug inside one action's handler costs that action, not the run: the model reads which
    action broke, the transcript's error stream keeps it, and the run goes on to its finish."""
    from rsched.engine.actions import executor

    def _boom(_action, _ctx):
        msg = "handler exploded"
        raise RuntimeError(msg)

    # a util: its own renderer reads `exit`, which a crash never set
    monkeypatch.setitem(executor.DISPATCH, "util", _boom)
    _d, ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        util("frob"),
        probe(),
        finish(),
    ])
    assert status == "ok"
    obs = next(e["payload"] for e in events if e["type"] == "observation")
    assert obs["kind"] == "util" and "RuntimeError: handler exploded" in obs["error"]
    err = next(e["payload"] for e in events if e["type"] == "error")
    assert err["where"] == "dispatch" and err["kind"] == "util"
    assert "OBSERVATION (util FAILED — engine error): RuntimeError: handler exploded" \
        in ep.calls[1]["messages"][-1]["content"]


def test_edit_file_replaces_its_anchor_and_teaches_on_a_miss(make_routine, scripted):
    """edit_file: revisions cost the diff, not the document — and the failure modes teach
    the fix (anchor not found → copy verbatim; ambiguous → extend or all: true)."""
    d, _ep, status, _, events = run_scripted(make_routine, scripted, [
        write_file("state/notes.md", content="alpha\nbeta\nalpha\n"),
        {"say": "s", "kind": "edit_file", "path": "state/notes.md",
         "anchor": "gamma", "replacement": "x"},                      # not found
        {"say": "s", "kind": "edit_file", "path": "state/notes.md",
         "anchor": "alpha", "replacement": "x"},                      # ambiguous
        {"say": "s", "kind": "edit_file", "path": "state/notes.md",
         "anchor": "alpha", "replacement": "omega", "all": True},     # replace all
        {"say": "s", "kind": "edit_file", "path": "state/notes.md",
         "anchor": "beta\n", "replacement": ""},                      # delete via ""
        finish(),
    ])
    assert status == "ok"
    obs = [e["payload"] for e in events if e["type"] == "observation"
           and e["payload"].get("kind") == "edit_file"]
    assert "not found" in obs[0]["error"] and "VERBATIM" in obs[0]["error"]
    assert "2 times" in obs[1]["error"] and "all: true" in obs[1]["error"]
    assert obs[2]["replacements"] == 2 and obs[3]["replacements"] == 1
    assert (d / "state" / "notes.md").read_text() == "omega\nomega\n"


def test_read_file_reads_several_paths_in_one_action(make_routine, scripted):
    """`paths` reads several files in ONE action — one observation section per file,
    failures inline instead of failing the batch."""
    _d, _ep, status, _, events = run_scripted(make_routine, scripted, [
        write_file("state/a.md", content="AAA"),
        write_file("state/b.md", content="BBB"),
        {"say": "s", "kind": "read_file", "paths": ["state/a.md", "state/b.md", "state/nope.md"]},
        finish(),
    ])
    assert status == "ok"
    obs = next(e["payload"] for e in events if e["type"] == "observation"
               and e["payload"].get("kind") == "read_file")
    assert [f["path"] for f in obs["files"]] == ["state/a.md", "state/b.md", "state/nope.md"]
    assert obs["files"][0]["content"] == "AAA" and obs["files"][1]["content"] == "BBB"
    assert "error" in obs["files"][2]


def test_util_list_with_a_name_returns_one_entry(make_routine, scripted):
    """`util name=list args=["<name>"]` returns ONE util's usage instead of re-dumping the
    whole catalog the prompt already carries."""
    d = make_routine(slug="lister")
    server = scripted_server(d)
    util_dir = server.libraries_home / "utils" / "frob"
    util_dir.mkdir(parents=True)
    util_dir.joinpath("main.py").write_text(
        '"""frob — frobnicates things.\n\nusage: gu frob TARGET [--json]\n\ntags: test\n"""\n',
        encoding="utf-8")
    (server.libraries_home / "utils" / "other").mkdir(parents=True)
    (server.libraries_home / "utils" / "other" / "main.py").write_text(
        '"""other — another util.\n\nusage: gu other\n\ntags: test\n"""\n', encoding="utf-8")
    scripted([
        util("list", args=["frob"]),
        finish(),
    ])
    status, run_dir = run_routine(d, server, run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    obs = next(e["payload"] for e in events if e["type"] == "observation"
               and e["payload"].get("kind") == "util")
    assert "frob — frobnicates things." in obs["listing"]
    assert "usage: gu frob TARGET" in obs["listing"]
    assert "other" not in obs["listing"]                # exactly one entry, not the catalog


def test_reading_a_stage_moves_the_phase_in_status_json(make_routine, scripted):
    """Reading a stage module IS the run's state transition: ctx.phase follows it and
    status.json (written every turn) carries the live phase — the phase-graph diagram's
    data path. A phase.json write is recipe-private state and moves nothing."""
    d = make_routine(slug="statusd")
    (d / "stages").mkdir()
    (d / "stages" / "measure.md").write_text("# Step: measure\n", encoding="utf-8")
    scripted([
        write_file("state/phase.json", content={"phase": "not-the-signal"}),
        {"say": "Entering the stage.", "kind": "read_file", "path": "stages/measure.md"},
        probe(),
        finish(),
    ])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"
    st = read_json(run_dir / "status.json")
    assert st["phase"] == "measure"


def test_edit_mode_is_one_rule_for_both_library_kinds():
    """write_util and write_rule patch through ONE anchor rule, shared with memory_write's edit
    mode, so a guard taught to one kind cannot be missing from the other — the rule kind's refusal
    of an empty anchor is the case in point: "" occurs between every two characters, and counted it
    reads as "occurs N× … set all: true", after which `all: true` would weave the replacement
    between every character."""
    from rsched.engine.actions.anchoredit import anchor_edit

    kw = {"current": "the util's current source", "verbatim_from": "<show>",
          "whole": "'content'"}
    text = "x = 1\ny = 2\nx = 1\n"
    assert anchor_edit(text, {"anchor": "", "all": True, "replacement": "z"}, **kw)[0] == ""
    assert "non-empty 'anchor'" in anchor_edit(text, {}, **kw)[1]
    assert "copy it VERBATIM" in anchor_edit(text, {"anchor": "q = 9"}, **kw)[1]
    assert "occurs 2×" in anchor_edit(text, {"anchor": "x = 1"}, **kw)[1]
    assert anchor_edit(text, {"anchor": "y = 2", "replacement": "y = 3"}, **kw) == (
        "x = 1\ny = 3\nx = 1\n", "")
    assert anchor_edit(text, {"anchor": "x = 1", "replacement": "x = 0", "all": True},
                        **kw)[0] == "x = 0\ny = 2\nx = 0\n"


def test_an_anchor_refusal_says_where_and_not_only_how_much():
    """A refused anchor edit names the LINES, so one retry fixes the call: an ambiguous anchor
    lists the lines it matched (cut at NAMED_LINES, with the remainder counted) and a missing one
    names the closest line there is, or says plainly that nothing resembles it — a caller told
    only a count can do nothing but guess a longer anchor and spend another turn, which is the
    cost measured across the fleet at about one memory_write in ten."""
    from rsched.engine.actions import anchoredit
    from rsched.engine.actions.anchoredit import anchor_edit

    kw = {"current": "the note", "verbatim_from": "<read>", "whole": "'content'"}
    text = "x = 1\ny = 2\nx = 1\n"
    ambiguous = anchor_edit(text, {"anchor": "x = 1"}, **kw)[1]
    assert "occurs 2×" in ambiguous and "at line(s) 1, 3" in ambiguous
    many = "\n".join(["dup"] * (anchoredit.NAMED_LINES + 3))
    crowded = anchor_edit(many, {"anchor": "dup"}, **kw)[1]
    assert f"at line(s) 1, 2, 3, 4, 5 and {3} more" in crowded
    near = anchor_edit(text, {"anchor": "y  =  2"}, **kw)[1]
    assert "copy it VERBATIM" in near and "the closest line is 2" in near and "'y = 2'" in near
    far = anchor_edit(text, {"anchor": "qqqqqqqqqqqq"}, **kw)[1]
    assert "no line in it resembles" in far
    assert anchoredit.occurrence_lines(text, "x = 1") == [1, 3]
    assert anchoredit.nearest_line(text, "   ") is None
