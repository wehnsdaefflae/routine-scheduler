"""A run's boot and its first prompt: what is materialized, swept, delivered and shown before the
model's first word, and what a slash command does at that point."""



from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events
from scripted_endpoint import (
    finish,
)
from scripted_run import TS, probe, run_scripted, scripted_server


def test_a_routine_without_a_main_md_is_decomposed_when_it_runs(make_routine, monkeypatch):
    """A routine created as (workflow + instruction) with no main.md — the wizard's clarify session
    — is decomposed on run: main.md + stages written, carrying the workflow's tools allowlist
    through."""
    from rsched.authoring import decompose as decompose_mod
    from rsched.authoring import recipe as recipe_mod
    from rsched.config import load_routine
    from rsched.engine.loop import runtime as runtime_mod

    d = make_routine(slug="clarifyish")
    (d / "main.md").unlink()                                   # make it un-decomposed
    (d / "instruction.md").write_text("Refine this draft.\n")
    monkeypatch.setattr(decompose_mod, "read_workflow", lambda home, slug: (
        {"tools": ["ask_user", "write_file", "finish"], "includes": ["ask-policy"], "version": 4}, ""))
    monkeypatch.setattr(recipe_mod, "head_commit", lambda home: "deadbee")
    monkeypatch.setattr(decompose_mod, "generate_recipe", lambda resolve, raw, instruction, **k: (
        "## Run flow\n1. ask\n## Completion criteria\ndone", {"ask-step": "ask the user"}))

    cfg, _ = load_routine(d)
    runtime_mod._ensure_decomposed(d, cfg, scripted_server(d))
    assert (d / "main.md").exists() and (d / "stages" / "ask-step.md").read_text().startswith("ask the user")
    import frontmatter
    meta = frontmatter.load(d / "main.md").metadata
    assert meta["tools"] == ["ask_user", "write_file", "finish"]              # allowlist carried through
    assert meta["materialized_from"]["slug"] == cfg.workflow_slug


def test_an_unreadable_message_is_logged_and_left_for_the_next_drain(tmp_path, caplog, monkeypatch):
    """An unreadable inbox file is skipped with a log trace and left for the next drain."""
    import logging
    from pathlib import Path

    from rsched.messages import inbox as inbox_mod

    d = tmp_path / "r"
    (d / "inbox").mkdir(parents=True)
    good = d / "inbox" / "msg-1.json"
    good.write_text('{"text": "hello"}', encoding="utf-8")
    bad = d / "inbox" / "msg-2.json"
    bad.write_text("secret", encoding="utf-8")
    real_read_text = Path.read_text

    def read_text(self, *args, **kwargs):
        if self == bad:
            raise PermissionError(13, "Permission denied", str(self))
        return real_read_text(self, *args, **kwargs)

    with monkeypatch.context() as m, caplog.at_level(logging.WARNING, logger="rsched.inbox"):
        m.setattr(Path, "read_text", read_text)
        out = inbox_mod.drain_messages(d, tmp_path / "consumed")
    assert out == [{"text": "hello", "via": "", "attachments": []}]
    assert bad.exists()                          # left in place for the next drain
    assert "cannot read msg-2.json" in caplog.text


def test_a_run_acts_observes_and_finishes(make_routine, scripted):
    d, ep, status, run_dir, events = run_scripted(make_routine, scripted, [
        {"say": "Write the artifact.", "kind": "write_file", "path": "state/out.txt",
         "content": "artifact"},
        finish(summary="Wrote state/out.txt with the artifact."),
    ])
    assert status == "ok"
    assert (d / "state" / "out.txt").read_text() == "artifact"
    assert [e["type"] for e in events] == ["header", "assistant_action", "observation", "assistant_action", "stopping_update", "finish"]
    assert (run_dir / "result.md").read_text().startswith("Wrote state/out.txt")
    st = read_json(run_dir / "status.json")
    assert st["state"] == "finished" and st["turn"] == 2 and st["usage"]["in"] > 0
    # the top-level system prompt carries the workflow + digest; the instruction is the compile
    # seed (baked into the steps), NOT a runtime prompt section
    system = ep.calls[0]["messages"][0]["content"]
    assert "# WORKFLOW" in system and "Test instruction" not in system and "no previous runs" in system


def test_stale_defer_marker_is_swept_at_run_start(make_routine, scripted):
    """A defer marker that outlived its run (crash mid-wait) must not be mistaken for an
    answer or warn-spam every future run — the next boot consumes it silently."""
    d = make_routine(slug="stale")
    atomic_write_json(d / "inbox" / "answer-q-old.json", {"qid": "q-old", "defer": True})
    _ep = scripted([probe(), finish()])
    status, _run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"
    assert not (d / "inbox" / "answer-q-old.json").exists()


def test_deferred_answer_reaches_next_run_digest(make_routine, scripted):
    d, _ep, _status, _run_dir, _events = run_scripted(make_routine, scripted, [
        {"say": "q", "kind": "ask_user", "question": "Favorite color?", "mode": "deferred"},
        finish(),
    ], slug="qcarry")
    qid = read_json(next((d / "questions" / "pending").glob("*.json")))["qid"]
    atomic_write_json(d / "inbox" / f"answer-{qid}.json", {"qid": qid, "text": "teal"})
    ep2 = scripted([probe(), finish(summary="noted teal")])
    status2, _run_dir2 = run_routine(d, scripted_server(d), run_ts="20260709-070000")
    assert status2 == "ok"
    system = ep2.calls[0]["messages"][0]["content"]
    assert "Favorite color?" in system and "teal" in system
    assert not list((d / "questions" / "pending").glob("*.json"))


def test_a_queued_message_opens_the_next_runs_prompt(make_routine, scripted):
    d = make_routine(slug="bootmsg")
    atomic_write_json(d / "inbox" / "msg-0.json", {"text": "priority: check the deploy"})
    ep = scripted([probe(), finish()])
    status, _ = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"
    assert "priority: check the deploy" in ep.calls[0]["messages"][0]["content"]


def test_command_only_wake_executes_without_a_reply(make_routine, scripted):
    """A conversation woken ONLY to run a slash command executes it and returns to idle
    WITHOUT any model turn or reply — the user keeps the speaking turn. The command +
    result are in the transcript (the chat renders them); no assistant_action, no finish
    event, result.md untouched."""
    d = make_routine(slug="cmdr")
    # a prior finished reply — the conversation is idle, resuming in place
    run_dir = d / "runs" / TS
    run_dir.mkdir(parents=True)
    (run_dir / "transcript.jsonl").write_text(
        '{"type":"header"}\n{"type":"finish","payload":{"status":"ok","summary":"prior reply","authored":true}}\n',
        encoding="utf-8")
    (run_dir / "result.md").write_text("prior reply\n", encoding="utf-8")
    atomic_write_json(run_dir / "status.json",
                      {"run_id": f"cmdr:{TS}", "state": "finished", "turn": 1})
    atomic_write_json(d / "inbox" / "msg-1.json",
                      {"text": "/read_file LEDGER.md", "command": True, "ts": "t",
                       "via": "web-converse"})
    ep = scripted([])   # NO scripted actions — the model must not be called at all
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS, resume_from=TS)
    assert status == "finished"
    assert ep.calls == []                                       # the model never spoke
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert not [e for e in events if e["type"] == "assistant_action"]
    assert len([e for e in events if e["type"] == "finish"]) == 1   # only the PRIOR reply
    injection = next(e for e in events if e["type"] == "user_injection"
                     and (e.get("payload") or {}).get("command"))
    assert injection["payload"]["text"] == "/read_file LEDGER.md"
    obs = next(e for e in events if e["type"] == "observation"
               and (e.get("payload") or {}).get("user_command"))
    assert obs["payload"]["kind"] == "read_file"
    assert (run_dir / "result.md").read_text().strip() == "prior reply"   # unchanged


def test_command_then_prose_replies_and_sees_the_result(make_routine, scripted):
    """A command followed by a PROSE message: the prose hands the turn to the assistant,
    which replies having seen the command's result — one leg, one reply."""
    d = make_routine(slug="cmdp")
    atomic_write_json(d / "inbox" / "msg-1.json",
                      {"text": "/read_file LEDGER.md", "command": True, "ts": "t1"})
    atomic_write_json(d / "inbox" / "msg-2.json",
                      {"text": "what did that say?", "ts": "t2"})
    ep = scripted([finish(summary="the ledger notes the routine's creation")])
    status, _run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"
    assert len(ep.calls) == 1                                   # the model replied once
    seen = ep.calls[0]["messages"]
    assert any("USER COMMAND" in m.get("content", "") and "routine created for tests"
               in m.get("content", "") for m in seen)          # command result in context
    assert any("what did that say?" in m.get("content", "") for m in seen)


def test_user_command_rides_the_same_enforcement_as_model_actions(make_routine, scripted):
    """A command outside the workflow's tools allowlist fails CLOSED with a teaching
    observation — the exact validate_action path a model action gets. An unknown command
    teaches its vocabulary the same way."""
    d = make_routine(slug="cmdg", workflow_md="""---
materialized_from: {slug: test-flow, commit: abc123, version: 1}
tools: [read_file, write_file]
---

## Run flow
1. Do the minimal thing, then finish.
""")
    atomic_write_json(d / "inbox" / "msg-1.json",
                      {"text": "/llm say hi", "command": True, "ts": "t1"})
    atomic_write_json(d / "inbox" / "msg-2.json",
                      {"text": "/spawn a child", "command": True, "ts": "t2"})
    ep = scripted([probe(), finish()])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"
    events, _ = read_events(run_dir / "transcript.jsonl")
    errors = [e["payload"] for e in events if e["type"] == "observation"
              and (e.get("payload") or {}).get("user_command")]
    assert len(errors) == 2 and all(p.get("error") for p in errors)
    cmd_msgs = [m["content"] for m in ep.calls[0]["messages"]
                if "USER COMMAND" in m.get("content", "")]
    # `/llm` is a RETIRED kind, whose error names where the capability went; `/spawn` is none
    assert any("COMMAND ERROR" in m and "/llm say hi" in m and "retired" in m for m in cmd_msgs)
    assert any("unknown command /spawn" in m for m in cmd_msgs)


def test_the_util_reminder_rides_the_kickoff_alone(make_routine, scripted):
    """The util nudge is said once, on the kickoff: a tail on every observation would be re-read
    for the whole run."""
    _d, ep, status, _, _events = run_scripted(make_routine, scripted, [
        probe(),
        probe("More work."),
        finish(),
    ])
    assert status == "ok"
    final_msgs = ep.calls[-1]["messages"]
    kickoff = final_msgs[1]["content"]
    assert kickoff.startswith("Begin run") and "[tools:" in kickoff
    observations = [m["content"] for m in final_msgs[2:] if m["role"] == "user"]
    assert observations and all("[tools:" not in c for c in observations)
