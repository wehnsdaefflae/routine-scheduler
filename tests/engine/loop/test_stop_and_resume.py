"""A run stopped, paused or ended and then continued: what the next leg's prompt replays, which
queued messages it may consume, and which counters it carries on."""

import json
import threading
import time
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.loop import control
from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events
from scripted_endpoint import (
    finish,
    subtask,
    util,
    wait_,
    write_file,
)
from scripted_run import TS, probe, run_scripted, scripted_server


def test_resume_rehydrates_and_continues(make_routine, scripted):
    """A resumed run reuses the same run dir, replays the prior transcript into its prompt, and
    continues (appending to the transcript) rather than restarting from step 1. The prior run
    ended with a model-authored finish, so the note frames a continued conversation."""
    d = make_routine(slug="res")
    scripted([probe("first work"), finish(summary="first pass done")])
    status1, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status1 == "ok"
    n1 = len(read_events(run_dir / "transcript.jsonl")[0])

    ep2 = scripted([write_file("state/more.txt", content="more", say="continuing"),
                    finish(summary="resumed and finished")])
    status2, run_dir2 = run_routine(d, scripted_server(d), run_ts=TS, resume_from=TS)
    assert status2 == "ok" and run_dir2 == run_dir
    assert (d / "state" / "more.txt").read_text() == "more"
    events2, _ = read_events(run_dir / "transcript.jsonl")
    assert len(events2) > n1                                    # appended, not restarted
    # the engine note is recorded VERBATIM (not as a stub), so the resumed leg replays what
    # the model actually read instead of a phantom "USER MESSAGE (injected mid-run)"
    assert any(e["type"] == "user_injection" and e["payload"].get("source") == "engine"
               and "the conversation continues in place" in e["payload"]["text"]
               for e in events2)
    # the resumed run's FIRST prompt carried the prior conversation + the resume note
    joined = " ".join(m["content"] for m in ep2.calls[0]["messages"])
    assert "state/probe.txt" in joined and "ENGINE NOTE" in joined
    st = read_json(run_dir / "status.json")
    assert st["state"] == "finished" and st["turn"] == 4      # continued past the first run's 2 turns
    assert st["outcome"] == "ok"                              # the finish outcome is stamped
    # usage reporting is CUMULATIVE across legs (ScriptedEndpoint bills 10 in / 5 out per
    # completion; 2 turns per leg): a resume must not zero the dashboard's numbers
    assert st["usage"]["in"] == 40 and st["usage"]["out"] == 20


def test_resume_preserves_cumulative_counters(make_routine, scripted):
    """status.json's util histogram survives a finish and a reopen: a leg that called no util must
    not zero what an earlier leg counted."""
    d = make_routine(slug="ctr")
    scripted([util("ghostutil"), finish(summary="leg one")])   # missing util → utils histogram
    status1, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status1 == "ok"
    st1 = read_json(run_dir / "status.json")
    assert st1["utils"].get("ghostutil", {}).get("missing") == 1   # leg 1 recorded it

    scripted([write_file("state/more.txt", content="more"), finish(summary="leg two")])
    status2, run_dir2 = run_routine(d, scripted_server(d), run_ts=TS, resume_from=TS)
    assert status2 == "ok" and run_dir2 == run_dir
    st2 = read_json(run_dir / "status.json")
    # the resumed leg called no util, yet the leg-1 histogram is preserved rather than zeroed
    assert st2["utils"].get("ghostutil", {}).get("missing") == 1


def test_converse_resume_delivers_message_and_allows_immediate_refinish(make_routine, scripted):
    """Continuing a FINISHED run (web converse): the waiting inbox message arrives as a visible
    user_injection AFTER the continued-conversation note — not as a system-prompt section — and
    the replayed observations seed the fabrication guard, so an immediate answer-and-refinish
    is accepted instead of pushing the model back to workflow step 1."""
    d = make_routine(slug="conv")
    scripted([probe("first work"), finish(summary="first pass done")])
    status1, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status1 == "ok"

    atomic_write_json(d / "inbox" / "msg-1.json",
                      {"text": "did you send the ping?", "via": "web-converse"})
    ep2 = scripted([finish(summary="first pass done — and yes, the ping went out")])
    status2, _ = run_routine(d, scripted_server(d), run_ts=TS, resume_from=TS)
    assert status2 == "ok"
    events, _ = read_events(run_dir / "transcript.jsonl")
    inj = [e["payload"] for e in events if e["type"] == "user_injection"]
    assert any("already ENDED" in p["text"] for p in inj)                # follow-up flavor…
    assert not any("was interrupted" in p["text"] for p in inj)          # …not crash recovery
    assert any(p["text"] == "did you send the ping?" for p in inj)       # the message is on record
    prompt = ep2.calls[0]["messages"]
    assert "did you send the ping?" in prompt[-1]["content"]      # …and the LAST user message
    assert "already ENDED (status ok)" in prompt[-2]["content"]   # preceded by the follow-up note
    assert "did you send the ping?" not in prompt[0]["content"]   # NOT a system-prompt section
    # the immediate re-finish was accepted: no fabrication-guard rejection
    assert not any(e["type"] == "observation" and e["payload"].get("rejected") for e in events)
    st = read_json(run_dir / "status.json")
    assert st["state"] == "finished" and st["turn"] == 3


def test_resume_leaves_next_run_inbox_queued(make_routine, scripted):
    """A RESUMED leg consumes only what is addressed to IT —
    the via-stamped conversation follow-up and answers to its OWN questions. A routine-page
    queued message (no user via) and an answer to an OLDER run's question must survive the
    resume untouched, so the next FRESH run reads them in its boot digest instead of a
    follow-up leg of an ended run eating them."""
    d = make_routine(slug="keepq")
    scripted([probe("first work"), finish(summary="first pass done")])
    status1, _ = run_routine(d, scripted_server(d), run_ts=TS)
    assert status1 == "ok"

    # the follow-up trigger (run page) + freight addressed to the NEXT fresh run
    atomic_write_json(d / "inbox" / "msg-1.json",
                      {"text": "quick follow-up", "via": "web-converse"})
    atomic_write_json(d / "inbox" / "msg-2.json",
                      {"text": "queued for the next run", "ts": "t"})
    # a detached task's result is THIS conversation's freight: the daemon wakes the idle owner
    # to deliver it, so a leg that left it queued would be woken for it for ever
    atomic_write_json(d / "inbox" / "msg-bg-t1.json",
                      {"text": "[background task finished] the scrape result",
                       "via": "background"})
    (d / "questions" / "pending").mkdir(parents=True, exist_ok=True)
    atomic_write_json(d / "questions" / "pending" / "q-20990101-000000-1.json",
                      {"qid": "q-20990101-000000-1", "question": "older run's ask?"})
    atomic_write_json(d / "inbox" / "answer-q-20990101-000000-1.json",
                      {"qid": "q-20990101-000000-1", "text": "the queued answer"})

    ep2 = scripted([finish(summary="follow-up handled")])
    status2, _ = run_routine(d, scripted_server(d), run_ts=TS, resume_from=TS)
    assert status2 == "ok"
    prompt = " ".join(m["content"] for m in ep2.calls[0]["messages"])
    assert "quick follow-up" in prompt                    # the trigger arrived
    assert "the scrape result" in prompt                  # the background result arrived
    # The freight is NAMED and never DELIVERED, or the leg would describe an answered decision
    # as still open. It appears in that one digest section and nowhere else.
    assert "QUEUED FOR THIS ROUTINE'S NEXT FRESH RUN" in prompt
    named = prompt.partition("QUEUED FOR THIS ROUTINE'S NEXT FRESH RUN")[2].partition("\n\n")[0]
    assert "queued for the next run" in named
    assert "queued for the next run" not in prompt.replace(named, "")
    assert "the queued answer" not in prompt
    assert not (d / "inbox" / "msg-bg-t1.json").exists()  # …and it was consumed
    # ...and every piece of freight is still queued for the next fresh run
    assert (d / "inbox" / "msg-2.json").exists()
    assert (d / "inbox" / "answer-q-20990101-000000-1.json").exists()
    assert (d / "questions" / "pending" / "q-20990101-000000-1.json").exists()


def test_resume_after_engine_forced_end_keeps_interruption_framing(make_routine, scripted):
    """A run that ended WITHOUT a model-authored finish (crash close-out, budget stop) resumes
    with the interruption note — not the continued-conversation one."""
    d = make_routine(slug="intr")
    scripted([probe("first work"), finish(summary="first pass done")])
    _, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    # rewrite history as if the engine died and the daemon closed the run out (authored: False)
    lines = [ln for ln in (run_dir / "transcript.jsonl").read_text(encoding="utf-8").splitlines()
             if '"type": "finish"' not in ln]
    lines.append(json.dumps({"ts": "2026-07-08T07:01:00+00:00", "type": "finish",
                             "payload": {"status": "failed", "summary": "engine exited rc=-9",
                                         "authored": False}}))
    (run_dir / "transcript.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    scripted([finish(summary="recovered and finished")])
    status, _ = run_routine(d, scripted_server(d), run_ts=TS, resume_from=TS)
    assert status == "ok"
    events, _ = read_events(run_dir / "transcript.jsonl")
    inj = [e["payload"]["text"] for e in events if e["type"] == "user_injection"]
    assert any("was interrupted" in t for t in inj)
    assert not any("already ENDED" in t for t in inj)


def test_orphaned_children_detection():
    from rsched.engine.loop.history import orphaned_children

    events = [
        {"type": "child_start", "payload": {"n": 1, "label": "seq", "mode": "sequential"}},
        {"type": "child_start", "payload": {"n": 2, "label": "par", "mode": "parallel"}},
        {"type": "child_end", "payload": {"n": 1, "status": "ok"}},   # #1 finished; #2 still running
    ]
    orphans = orphaned_children(events)
    assert [o["n"] for o in orphans] == [2] and orphans[0]["mode"] == "parallel"
    # everything ended → no orphans
    assert orphaned_children([*events, {"type": "child_end", "payload": {"n": 2}}]) == []


def test_resume_marks_orphaned_children_dead(make_routine, scripted):
    """A run killed with a child RUNNING (a thread that dies with the process) resumes with the
    child marked aborted in the transcript and an ENGINE NOTE, so the model doesn't `wait` forever
    for a child that will never finish."""
    d = make_routine(slug="orph")
    scripted([probe("did initial work"), finish(summary="pass one")])
    _, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    # rewrite history: keep header + turn-1 pair, then a subtask's started pair + its child_start
    # with NO child_end (as if the process died while the child thread was still running)
    keep = [ln for ln in (run_dir / "transcript.jsonl").read_text(encoding="utf-8").splitlines()
            if json.loads(ln).get("type") == "header" or json.loads(ln).get("turn") == 1]
    keep.append(json.dumps({"ts": "2026-07-08T07:01:00+00:00", "type": "assistant_action",
                            "turn": 2, "payload": subtask("CHILD: the tail.", label="tail")}))
    keep.append(json.dumps({"ts": "2026-07-08T07:01:01+00:00", "type": "child_start",
                            "payload": {"n": 1, "label": "tail", "mode": "sequential", "depth": 1,
                                        "transcript": "sub/1/transcript.jsonl"}}))
    keep.append(json.dumps({"ts": "2026-07-08T07:01:02+00:00", "type": "observation", "turn": 2,
                            "payload": {"kind": "child", "mode": "sequential", "n": 1, "label": "tail", "started": True}}))
    (run_dir / "transcript.jsonl").write_text("\n".join(keep) + "\n", encoding="utf-8")

    ep2 = scripted([finish(summary="picked up, re-issued nothing")])
    status, _ = run_routine(d, scripted_server(d), run_ts=TS, resume_from=TS)
    assert status == "ok"
    assert all(s in json.dumps(ep2.calls[0]["messages"]) for s in ("died with the leg", "sub/1"))
    # the orphan was closed out in the transcript (aborted) so a re-resume won't re-detect it
    events, _ = read_events(run_dir / "transcript.jsonl")
    end = next(e for e in events if e["type"] == "child_end" and e["payload"].get("n") == 1)
    assert end["payload"]["status"] == "aborted"


def test_a_resumed_leg_numbers_its_children_after_the_earlier_legs(make_routine, scripted):
    """A resumed leg starts its child ALLOWANCE at zero again but not its child NUMBERS, which
    name directories still on disk: a second `sub/1/` would run inside the first child's
    directory and hand the first child's artifact back as its own."""
    d = make_routine(slug="legs")
    scripted([
        ("CHILD-A", write_file("artifacts/a.md", content="from leg one")),
        ("CHILD-A", finish(summary="leg one child")),
        subtask("CHILD-A: leg one.", label="one"),
        wait_(n=1),
        finish(summary="leg one done"),
    ])
    _, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    ep = scripted([
        ("CHILD-B", finish(summary="leg two child wrote nothing")),
        subtask("CHILD-B: leg two.", label="two"),
        wait_(n=2),
        finish(summary="leg two done"),
    ])
    status, _ = run_routine(d, scripted_server(d), run_ts=TS, resume_from=TS)
    assert status == "ok"
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert [e["payload"]["n"] for e in events if e["type"] == "child_start"] == [1, 2]
    first, _ = read_events(run_dir / "sub" / "1" / "transcript.jsonl")
    assert [e["type"] for e in first].count("header") == 1      # one child per directory
    assert not (run_dir / "sub" / "2" / "artifacts").exists()    # a workspace of its own
    ends = [e["payload"] for e in events if e["type"] == "child_end"]
    assert ends[0]["collected"] == ["artifacts/from-sub-1/a.md"]
    assert "collected" not in ends[1]                            # it handed back nothing
    told = [str(m.get("content")) for m in ep.calls[-1]["messages"]
            if "leg two child wrote nothing" in str(m.get("content"))]
    assert told and not any("Collected into your artifacts/" in m for m in told)


def test_a_paused_run_asks_the_model_nothing_until_it_is_released(make_routine, scripted):
    d = make_routine(slug="pauser")
    control_file = d / "runs" / TS / "control.json"

    def act_and_pause():
        atomic_write_json(control_file, {"pause": True})
        return probe()

    ep = scripted([act_and_pause, finish()])
    asked_while_paused: list[int] = []

    def release_once_paused():
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if (read_json(control_file.parent / "status.json") or {}).get("state") == "paused":
                break
            time.sleep(0.02)
        asked_while_paused.append(len(ep.calls))
        atomic_write_json(control_file, {"pause": False})

    releaser = threading.Thread(target=release_once_paused)
    releaser.start()
    status, _run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    releaser.join()
    assert status == "ok"
    assert asked_while_paused == [1] and len(ep.calls) == 2


@pytest.mark.parametrize("aborted", [False, True], ids=["released", "aborted"])
def test_the_time_a_run_is_paused_is_not_billed(tmp_path, monkeypatch, aborted):
    """However the pause ends, the wait goes back to the wall-clock budget."""
    clock, credited = [0.0], []
    path = tmp_path / "control.json"
    atomic_write_json(path, {"pause": True})

    def sleep(_seconds):
        clock[0] += 600
        if not aborted:
            atomic_write_json(path, {"pause": False})

    monkeypatch.setattr(control, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep))
    loop = SimpleNamespace(_aborted=lambda: aborted and clock[0] > 0, ctx=SimpleNamespace(
        root_run_dir=tmp_path, place=None, write_status=lambda _state: None,
        credit_suspended=credited.append))
    with pytest.raises(control.RunAborted) if aborted else nullcontext():
        control.pause_gate(loop, poll_s=1)
    assert credited == [600]


def test_a_run_whose_reserved_turn_refused_an_action_can_be_resumed(make_routine, scripted):
    """The refusal is stored without result fields, and a resume re-renders every stored
    observation: a renderer that read a result there would make the run impossible to resume."""
    d, _ep, status, _run_dir, _events = run_scripted(make_routine, scripted, [
        *[write_file(f"state/p{i}.txt", say=f"Step {i}.") for i in range(12)],
    ], budgets={"max_turns": 10})
    assert status == "partial"
    ep2 = scripted([write_file("state/after.txt"), finish(summary="picked up again")])
    status2, _ = run_routine(d, scripted_server(d), run_ts=TS, resume_from=TS)
    assert status2 == "ok"
    replayed = " ".join(m["content"] for m in ep2.calls[0]["messages"])
    assert ("OBSERVATION (write_file REJECTED): the reserved finish turn executes nothing "
            "but `finish`") in replayed


def test_a_deferred_finish_replays_the_message_the_model_read(make_routine, scripted):
    """A resumed leg rebuilds its prompt from the transcript, so the deferral is recorded in its
    own words: a replay of the rung's keys alone would lose what the finish still owes."""
    d, _ep, status, _run_dir, _events = run_scripted(make_routine, scripted, [
        finish(),                                    # the fabrication guard sets it aside
        probe(), finish(summary="done for real")])
    assert status == "ok"
    ep2 = scripted([finish(summary="and still done")])
    run_routine(d, scripted_server(d), run_ts=TS, resume_from=TS)
    replayed = " ".join(m["content"] for m in ep2.calls[0]["messages"])
    assert "OBSERVATION (finish REJECTED): you have not executed a single action" in replayed
    assert '"rejected": true' not in replayed
