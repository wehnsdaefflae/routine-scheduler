"""Once-only guards fire once per GUARD SCOPE — the whole run for a routine, the current reply
for a conversation — and a resumed leg rebuilds them from the transcript (engine/loop/guardscope.py).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from assist_builders import TS, assist_rule, grant_write_root, hold_rule
from helpers import seed_local_reminders, server_for, set_capabilities, transcript_events
from prompt_loops import REF, loop_with_prompt
from rsched.endpoints.base import EndpointError
from rsched.engine.assists.state import AssistState
from rsched.engine.finish import opentabs
from rsched.engine.loop import guardscope, hold
from rsched.engine.loop.runtime import run_routine
from rsched.engine.reminders.layer import ReminderState
from rsched.reminders import assist_stats
from rsched.reminders import store as rem_store
from rsched.reminders.store import Reminder
from rsched.runs import finishline
from scripted_endpoint import finish, util, write_file


def _down() -> EndpointError:
    """The leg ends here — the shape a crash or a restart leaves: an unauthored finish."""
    return EndpointError("provider down")


def _observed(run_dir) -> list[str]:
    return [e["payload"].get("kind") for e in transcript_events(run_dir)
            if e["type"] == "observation"]


def _reminder(d, regex: str) -> None:
    set_capabilities(d, reminders="local")
    seed_local_reminders(d, [Reminder(id="rem-1", regex=regex, description="it clobbers x",
                                      scope="local", created_run="r:1",
                                      stats=rem_store.blank_stats())], {})


# --- a routine: once per RUN, across every leg of it -------------------------------------------

def test_a_hold_confirmed_before_a_resume_is_not_held_again(make_routine, scripted):
    """Re-emitting a held action IS the confirmation to proceed — and stays so after a restart.
    The label the hold asked for still lands on the far side: the hold is the run's, so the
    label it is owed is the run's too."""
    d = make_routine(slug="scope")
    server = server_for(d)
    _reminder(d, r"^write_file path=state/x\.txt")
    scripted([write_file("state/x.txt"), _down()])
    assert run_routine(d, server, run_ts=TS)[0] == "failed"

    labelled = {**write_file("state/y.txt"),
                "remind_feedback": {"id": "rem-1", "label": "didnt"}}
    scripted([write_file("state/x.txt"), labelled, finish()])
    status, run_dir = run_routine(d, server, run_ts=TS, resume_from=TS)
    assert status == "ok"
    assert _observed(run_dir) == ["reminder_hold", "write_file", "write_file"]
    stats = rem_store.load_local(d)[0][0].stats
    assert stats["fires"] == 1 and stats["didnt"] == 1


def _repeated_failure_rule(make_routine):
    """A routine holding a rule that speaks up on the SECOND failure of one call."""
    d = make_routine(slug="scope")
    server = server_for(d)
    assist_rule(server, "fix-the-cause", "observation", "repeated-failure", "change route now")
    hold_rule(d, ["fix-the-cause"])
    return d, server


def _fires(d) -> int:
    state = assist_stats.state_path(d)
    return json.loads(state.read_text())["fix-the-cause/m"]["fires"] if state.is_file() else 0


def test_an_observation_assist_does_not_fire_again_after_a_resume(make_routine, scripted):
    """The line was said on the second failure of a call; after a restart the same call fails
    twice more and the line is not repeated."""
    d, server = _repeated_failure_rule(make_routine)
    scripted([util("nonexistent-util"), util("nonexistent-util"), _down()])
    assert run_routine(d, server, run_ts=TS)[0] == "failed"
    second = [e for e in transcript_events(d / "runs" / TS) if e["type"] == "observation"][1]
    assert second["payload"]["assists"] == ["fix-the-cause/m"]     # the record names the fire

    scripted([util("nonexistent-util"), util("nonexistent-util"), write_file("state/a.txt"),
              finish()])
    status, _run_dir = run_routine(d, server, run_ts=TS, resume_from=TS)
    assert status == "ok" and _fires(d) == 1


@pytest.mark.parametrize(("call", "fires"), [("nonexistent-util", 1), ("another-missing", 0)])
def test_a_calls_failures_are_counted_across_a_resume(make_routine, scripted, call, fires):
    """One failure per leg is two failures of one call in one run. The tally stays per CALL: a
    different call failing after the restart is on its first."""
    d, server = _repeated_failure_rule(make_routine)
    scripted([util("nonexistent-util"), _down()])
    assert run_routine(d, server, run_ts=TS)[0] == "failed"
    assert _fires(d) == 0
    scripted([util(call), write_file("state/a.txt"), finish()])
    status, run_dir = run_routine(d, server, run_ts=TS, resume_from=TS)
    assert status == "ok" and _fires(d) == fires
    fired = [e["payload"]["kind"] for e in transcript_events(run_dir)
             if e["type"] == "observation" and "fix-the-cause/m" in (
                 e["payload"].get("assists") or [])]
    assert fired == ["util"] * fires


def test_a_boundary_assist_does_not_fire_again_after_a_resume(make_routine, scripted):
    """The user corrected the run in flight, the correction line was said; after a restart the
    user corrects it again — the boundary note is not repeated."""
    from rsched.messages.inbox import file_message

    d = make_routine(slug="scope")
    server = server_for(d)
    assist_rule(server, "fix-the-cause", "boundary", "user-corrected", "name the intention")
    hold_rule(d, ["fix-the-cause"])

    def correcting(path: str):
        def act():
            file_message(d, "no — use the short form", via="web")   # delivered next boundary
            return write_file(path)
        return act

    scripted([correcting("state/a.txt"), write_file("state/b.txt"), _down()])
    assert run_routine(d, server, run_ts=TS)[0] == "failed"
    scripted([correcting("state/c.txt"), write_file("state/d.txt"), finish()])
    status, run_dir = run_routine(d, server, run_ts=TS, resume_from=TS)
    assert status == "ok"
    notes = [e["payload"] for e in transcript_events(run_dir) if e["type"] == "user_injection"
             and "[RULE" in e["payload"].get("text", "")]
    assert len(notes) == 1, notes
    assert notes[0]["assists"] == ["fix-the-cause/m"]


def test_the_assist_finish_deferral_does_not_recur_after_a_resume(make_routine, scripted):
    """A run is held at its finish by an assist at most once — a restart between the deferral
    and the next finish does not buy the rule a second negotiation."""
    d = make_routine(slug="scope")
    server = server_for(d)
    assist_rule(server, "visual-check", "pre-finish", "rendered-output-unseen", "look at it")
    hold_rule(d, ["visual-check"])
    scripted([write_file("artifacts/report.html"), finish(), _down()])
    assert run_routine(d, server, run_ts=TS)[0] == "failed"

    scripted([finish(), finish()])
    status, run_dir = run_routine(d, server, run_ts=TS, resume_from=TS)
    assert status == "ok"
    deferred = [e["payload"] for e in transcript_events(run_dir) if e["type"] == "observation"
                and e["payload"].get("assist")]
    assert len(deferred) == 1, deferred
    assert deferred[0]["assists"] == ["visual-check/m"]


def test_the_verifier_does_not_challenge_a_line_twice_across_a_resume(make_routine, scripted,
                                                                      monkeypatch):
    """One objection per claimed line, and the model keeps the last word — a resumed leg that
    re-asserts the verdict is not argued with again; the dispute is recorded instead."""
    from rsched.engine.finish import verifier

    d = make_routine(slug="scope")
    server = server_for(d)
    finishline.save(d, {"outcomes": [{"text": "the PDF is verified", "judge": "run"}]},
                    now="t")
    monkeypatch.setattr(verifier, "refuted", lambda loop, claims, summary: [
        {"id": "g1", "text": "the PDF is verified", "evidence": "no action opened it"}])
    claim = {**finish(summary="Verified."), "accounting": ["g1 met: I verified it"]}
    scripted([write_file("state/probe.txt"), claim, _down()])
    assert run_routine(d, server, run_ts=TS)[0] == "failed"

    scripted([claim, claim])
    status, run_dir = run_routine(d, server, run_ts=TS, resume_from=TS)
    assert status == "ok"
    challenged = [e for e in transcript_events(run_dir) if e["type"] == "observation"
                  and e["payload"].get("claims_unsupported")]
    assert len(challenged) == 1
    row = finishline.load(d)["outcomes"][0]
    assert row["status"] == "met" and row["disputed"] == "no action opened it"


def test_a_repo_found_clean_stays_an_undo_point_across_a_resume(make_routine, scripted,
                                                                tmp_path):
    """HEAD restores what the run found — for the whole run. Asked afresh after a restart, the
    run's own first edit read as uncommitted work and its next edit into the same clean repo
    was held: the false positive the clean-tree check exists to remove, one leg later."""
    d = make_routine(slug="scope")
    server = server_for(d)
    assist_rule(server, "git-checkpoint", "pre-action", "uncheckpointed-repo-write", "commit first")
    hold_rule(d, ["git-checkpoint"])
    repo = tmp_path / "project"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run([*git, "init", "-q"], check=True)
    (repo / "README").write_text("r", encoding="utf-8")
    subprocess.run([*git, "add", "README"], check=True)
    subprocess.run([*git, "commit", "-qm", "init"], check=True)
    grant_write_root(d, repo)
    scripted([write_file(str(repo / "a.py"), content="a"), _down()])
    assert run_routine(d, server, run_ts=TS)[0] == "failed"
    first = next(e for e in transcript_events(d / "runs" / TS) if e["type"] == "observation")
    assert Path(first["payload"]["undo_point"]) == repo     # named on the write it let through

    scripted([write_file(str(repo / "b.py"), content="b"),
              write_file(str(repo / "c.py"), content="c"), finish()])
    status, run_dir = run_routine(d, server, run_ts=TS, resume_from=TS)
    assert status == "ok"
    assert _observed(run_dir) == ["write_file", "write_file", "write_file"]
    assert (repo / "b.py").read_text(encoding="utf-8") == "b"


# --- a conversation: once per REPLY ------------------------------------------------------------

def test_a_new_reply_starts_fresh_while_a_resumed_reply_keeps_its_guards(make_routine,
                                                                         scripted, tmp_path):
    """Each reply is a new task, so reply 1's confirmed action is held again in reply 2; reply 2
    resumed is still reply 2: its re-emit runs, and the same action after it is held again."""
    from rsched.core.paths import atomic_write_json

    convs = tmp_path / "conversations"
    convs.mkdir()
    made = make_routine(slug="c-scope")
    d = convs / made.name
    made.rename(d)
    server = server_for(d)
    server.conversations_home = convs
    server.routines_home = convs
    _reminder(d, r"^write_file path=state/x\.txt")

    scripted([write_file("state/x.txt"), write_file("state/x.txt"), finish(summary="one")])
    assert run_routine(d, server, run_ts=TS)[0] == "ok"
    assert _observed(d / "runs" / TS) == ["reminder_hold", "write_file"]

    atomic_write_json(d / "inbox" / "msg-1.json", {"text": "and again", "via": "web-converse"})
    scripted([write_file("state/x.txt"), _down()])                 # reply 2: held afresh
    assert run_routine(d, server, run_ts=TS, resume_from=TS)[0] == "failed"
    assert _observed(d / "runs" / TS)[2:] == ["reminder_hold"]

    scripted([*[write_file("state/x.txt")] * 3, finish(summary="two")])
    status, run_dir = run_routine(d, server, run_ts=TS, resume_from=TS)   # reply 2, resumed
    assert status == "ok"
    assert _observed(run_dir)[3:] == ["write_file", "reminder_hold", "write_file"]


# --- the scope, and what each ledger is rebuilt from -------------------------------------------

def _ctx(tmp_path, *, conversation: bool) -> SimpleNamespace:
    convs = tmp_path / "conversations"
    home = convs if conversation else tmp_path / "routines"
    return SimpleNamespace(routine=SimpleNamespace(dir=home / "x"),
                           server=SimpleNamespace(conversations_home=convs))


def _fin(*, authored: bool) -> dict:
    return {"type": "finish", "payload": {"status": "ok", "authored": authored}}


def _act(turn: int, action: dict) -> dict:
    return {"type": "assistant_action", "turn": turn, "payload": action}


def _obs(turn: int, **payload) -> dict:
    return {"type": "observation", "turn": turn, "payload": payload}


def test_the_scope_is_the_run_for_a_routine_and_the_reply_for_a_conversation(tmp_path):
    reply1 = [_act(1, util("u")), _obs(1, kind="util", exit=0), _fin(authored=True)]
    reply2 = [{"type": "user_injection", "payload": {"text": "and now b"}},
              _act(2, util("u")), _obs(2, kind="util", exit=0)]
    interrupted = [*reply1, *reply2, _fin(authored=False)]
    routine = _ctx(tmp_path, conversation=False)
    conversation = _ctx(tmp_path, conversation=True)
    # a routine: every leg is the same run, a finish authored or not
    assert guardscope.in_scope(routine, reply1) == reply1
    assert guardscope.in_scope(routine, interrupted) == interrupted
    # a conversation: the leg after a reply was handed back opens the next one…
    assert guardscope.in_scope(conversation, reply1) == []
    # …the leg after an engine-written finish continues the reply it interrupted…
    assert guardscope.in_scope(conversation, interrupted) == [*reply2, _fin(authored=False)]
    # …the first reply has nothing before it…
    first = [_act(1, util("u")), _fin(authored=False)]
    assert guardscope.in_scope(conversation, first) == first
    # …and slash commands run while the turn was the user's hand nothing over
    commands = [*reply1, {"type": "user_injection", "payload": {"text": "/x", "command": True}},
                {"type": "observation", "payload": {"kind": "util", "user_command": True}}]
    assert guardscope.in_scope(conversation, commands) == []


#: What the loop records when it lifts the provider's grammar for the rest of a run.
SCHEMA_OFF = {"type": "error", "turn": 7, "payload": {
    "where": "schema", "attempt": 0,
    "message": "provider response-format disabled for the rest of the run: repeat-streak "
               "shedding rescued it twice — the grammar is suppressing fields for this model"}}


def _bare_loop(tmp_path, *, conversation: bool) -> SimpleNamespace:
    """What a rebuild reads of a loop whose `configure` has just built every ledger empty."""
    return SimpleNamespace(ctx=_ctx(tmp_path, conversation=conversation), _schema_off=False,
                           reminders=ReminderState(), assists=AssistState())


def test_each_ledger_is_rebuilt_from_what_its_events_record(tmp_path):
    events = [
        _act(1, write_file("state/x.txt")),
        _obs(1, kind="reminder_hold", action="write_file path=state/x.txt",
             reminders=[{"id": "rem-1"}]),
        _act(2, write_file("/p/repo/a.py")),
        _obs(2, kind="assist_hold", action="write_file path=/p/repo/a.py",
             assists=["git-checkpoint/m"]),
        _act(3, write_file("/q/repo/b.py")),
        _obs(3, kind="write_file", path="/q/repo/b.py", bytes=1, undo_point="/q/repo",
             assists=["ask-policy/m"]),
        {"type": "user_injection", "payload": {"text": "[RULE …]", "source": "engine",
                                               "assists": ["fix-the-cause/m"]}},
        {"type": "user_injection", "payload": {"text": "… ARCHIVED …", "source": "engine",
                                               "evict_warning": True}},
        _act(4, finish()),
        _obs(4, kind="finish", rejected=True, assist=True, assists=["decision-record/m"],
             message="m"),
        _act(5, finish()),
        _obs(5, kind="finish", rejected=True, claims_unsupported=["d1", "g2"], message="m"),
        _obs(6, kind="finish", rejected=True, recipe_verdict=True, message="m"),
        _obs(7, kind="finish", rejected=True, **{opentabs.KEY: ["research"]}, message="m"),
        {"type": "user_injection", "payload": {"text": "… window …", "source": "engine",
                                               "substitution_floor": 64_000}},
        _obs(8, kind="util", exit=0, ingested={"util": "mail", "sources": ["mail"], "turn": 8}),
        SCHEMA_OFF,
    ]
    loop = _bare_loop(tmp_path, conversation=False)
    guardscope.rebuild(loop, events)
    spent = hold.reminder_key("rem-1", "write_file path=state/x.txt")   # until that one runs
    assert loop.holds == {("reminder", spent), ("rule", "write_file path=/p/repo/a.py")}
    assert loop.assists.fired == {"git-checkpoint/m", "ask-policy/m", "fix-the-cause/m",
                                  "decision-record/m"}
    assert loop.assists.finish_deferred is True
    assert loop.assists.undo_points == {Path("/q/repo")}
    assert loop._challenged == {"d1", "g2"}
    assert loop._evict_warned is True
    assert loop.reminders.owed == {"rem-1": 1}
    assert loop._recipe_asked is True and loop._tabs_asked is True
    assert loop._substitution_floor == 64_000
    assert loop.ingested == {"util": "mail", "sources": ["mail"], "turn": 8}
    assert loop._schema_off is True
    # the next reply of a conversation reads none of it
    loop = _bare_loop(tmp_path, conversation=True)
    guardscope.rebuild(loop, [*events, _fin(authored=True)])
    assert (loop.holds, loop.assists.fired, loop._challenged, loop.reminders.owed) == (
        set(), set(), set(), {})
    assert loop.assists.finish_deferred is False and loop._evict_warned is False
    assert (loop._recipe_asked, loop._tabs_asked, loop._schema_off) == (False, False, False)
    assert loop._substitution_floor == 0 and loop.ingested is None


@pytest.mark.parametrize(("events", "off"), [
    ([], False),
    ([{"type": "error", "payload": {"where": "schema", "attempt": 1,
                                    "message": "invalid JSON in the reply"}}], False),
    ([SCHEMA_OFF], True),
])
def test_only_the_decision_to_lift_the_grammar_for_good_is_carried(events, off):
    assert guardscope.schema_off_from(events) is off


def _pair(turn: int, action: dict, **obs) -> list[dict]:
    return [_act(turn, action), _obs(turn, **obs)]


@pytest.mark.parametrize(("events", "tally"), [
    pytest.param([*_pair(1, util("nope"), kind="util", exit=2, error="no such util"),
                  *_pair(2, util("nope"), kind="util", exit=2, error="no such util"),
                  *_pair(3, util("fine"), kind="util", exit=0),
                  *_pair(4, util("other"), kind="util", exit=2, error="no such util")],
                 {"util:nope": 2, "util:other": 1}, id="one-count-per-call"),
    pytest.param([*_pair(3, util("nope"), kind="reminder_hold", reminders=[{"id": "rem-1"}]),
                  *_pair(4, util("nope"), kind="assist_hold", lines=["why"], assists=["r/a"],
                         rides="write_file path=x"),
                  *_pair(5, util("nope"), kind="provenance_hold", key="k", ingested={"turn": 1})],
                 {}, id="a-held-action-never-ran"),
    pytest.param([_obs(9, kind="util", exit=2, error="boom")], {},
                 id="an-observation-with-no-action"),
])
def test_the_failure_tally_is_rebuilt_as_the_live_loop_counts_it(events, tally):
    """The live loop's own key and its own gate: a hold counted here, or a call guessed for an
    observation a killed leg left alone, would make a resumed run answer for failures it never
    had."""
    assert guardscope.failures_from(None, events) == tally


def test_the_label_ledger_replays_in_the_order_the_live_turn_applies_it():
    """Nothing extra is recorded for a label — it rides its action — so the rebuild has to
    settle each one exactly as `reminders/ops._apply_feedback` did: against a hold still owed, after
    the hold of that very action, once per finish payload, and never for an action the
    reserved finish turn refused to run."""
    from rsched.engine.actions.chain import RESERVED_REFUSAL
    from rsched.engine.reminders import resume

    def act(turn, rid=""):
        fb = {"remind_feedback": {"id": rid, "label": "did"}} if rid else {}
        return _act(turn, {**write_file("state/x.txt"), **fb})

    def held(turn, *ids):
        return _obs(turn, kind="reminder_hold", action="write_file path=state/x.txt",
                    reminders=[{"id": i} for i in ids])

    events = [
        act(1, "rem-0"), _obs(1, kind="write_file", bytes=1),   # no hold behind it: nothing
        act(2), held(2, "rem-1", "rem-2"),                       # one hold, two owed
        act(3, "rem-1"), _obs(3, kind="write_file", bytes=1),   # rem-1 labelled
        act(4, "rem-3"), held(4, "rem-3"),                       # held, then labelled
        act(5, "rem-2"), _obs(5, kind="write_file", rejected=True, reason=RESERVED_REFUSAL),
    ]
    loop = SimpleNamespace(reminders=ReminderState(), assists=AssistState())
    resume.rebuild(loop, events)
    assert loop.reminders.owed == {"rem-2": 1}
    labelled = {**finish(), "remind_feedback": {"id": "rem-2", "label": "did"}}
    events += [_act(6, labelled), _obs(6, kind="finish", rejected=True, message="m"),
               _act(7, labelled)]                                # the gate handed it back
    resume.rebuild(loop, events)
    assert loop.reminders.owed == {} and len(loop.reminders.replayed) == 1


def test_the_eviction_warning_is_given_once_across_a_resume(make_routine):
    """The resumed leg's window is replayed in full and evicted again — the warning that the
    middle is about to go was given, once, and the resumed boot knows it."""
    from rsched.engine.loop.boot import boot
    from rsched.engine.loop.loop import EngineLoop
    from rsched.engine.prompt.window import compact_if_needed, note_prompt_size

    first = loop_with_prompt(make_routine)
    first._schema_off = True
    note_prompt_size(first, REF, {"in": 100_000, "cached_in": 50_000, "cache_write": 10_000})
    compact_if_needed(first, None, REF)
    assert first._evict_warned is True
    notes = [e["payload"] for e in transcript_events(first.ctx.run_dir)
             if e["type"] == "user_injection" and e["payload"].get("evict_warning")]
    assert len(notes) == 1 and "about to be ARCHIVED" in notes[0]["text"]

    resumed = EngineLoop(first.ctx, "## Run flow", "instr", resume=True)
    assert resumed._evict_warned is False
    boot(resumed)
    assert resumed._evict_warned is True


def test_a_resumed_leg_applies_the_op_an_asked_back_finish_carried():
    """The live run withdraws an asked-back op from the replay ledger; the rebuild has to as
    well, or the finish that carries it again after a restart applies nothing."""
    from rsched.engine.reminders import resume
    from rsched.engine.reminders.fields import replay_key

    op = {"op": "add", "regex": "^x", "description": "c", "scope": "global"}
    events = [{"type": "assistant_action", "turn": 1,
               "payload": {"kind": "finish", "remind": op}},
              {"type": "observation", "turn": 1,
               "payload": {"kind": "finish", "rejected": True, "asked_back": True}}]
    loop = SimpleNamespace(reminders=ReminderState(), assists=AssistState())
    resume.rebuild(loop, events[:1])
    assert loop.reminders.replayed == {replay_key("remind", op)}
    resume.rebuild(loop, events)
    assert loop.reminders.replayed == set()


def test_an_op_a_finish_applied_stays_applied_when_another_gate_hands_the_finish_back():
    """Only the asked-back op was withdrawn; re-sent after any other refusal it is a replay."""
    from rsched.engine.reminders import resume
    from rsched.engine.reminders.fields import replay_key

    op = {"op": "add", "regex": "^x", "description": "c", "scope": "local"}
    events = [_act(1, {**finish(), "remind": op}),
              _obs(1, kind="finish", rejected=True, message="unfinished")]
    loop = SimpleNamespace(reminders=ReminderState(), assists=AssistState())
    resume.rebuild(loop, events)
    assert loop.reminders.replayed == {replay_key("remind", op)}


def test_an_action_a_restart_cut_off_labels_nothing():
    """Its observation was never written, so the next turn's must not be read as its own."""
    from rsched.engine.reminders import resume

    held = _obs(1, kind="reminder_hold", reminders=[{"id": "rem-1"}])
    cut_off = _act(2, {**write_file("a"), "remind_feedback": {"id": "rem-1", "label": "did"}})
    loop = SimpleNamespace(reminders=ReminderState(), assists=AssistState())
    for after in ([_obs(3, kind="outcome_unknown")],
                  [_act(2, finish()), _obs(2, kind="finish", rejected=True, message="m")]):
        resume.rebuild(loop, [_act(1, write_file("a")), held, cut_off, *after])
        assert loop.reminders.owed == {"rem-1": 1}
