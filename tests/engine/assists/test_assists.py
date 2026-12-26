"""A rule's assists through a real run: which moment each reaches the model at, once per run, only
for the rules the run holds right now, and never at the cost of the run's own work."""

import json

import pytest

from assist_builders import TS, assist_rule, hold_rule
from helpers import prompt_text, server_for
from rsched.core.paths import atomic_write_json
from rsched.engine.assists import predicates
from rsched.engine.loop.runtime import run_routine
from rsched.messages.inbox import file_message
from rsched.reminders import assist_stats
from rsched.runs.transcript import read_events
from scripted_endpoint import finish, util, write_file

FAIL = util("nonexistent-util")
#: A rule about a call that keeps failing, as `held` takes one.
REPEATED = ("fix-the-cause", "observation", "repeated-failure", "change route now")


@pytest.fixture
def held(make_routine):
    """Makes a routine whose library has one rule with one assist, held unless `held=False`."""
    def make(slug, moment, predicate, line, *, held=True):
        d = make_routine(slug="assistr")
        server = server_for(d)
        assist_rule(server, slug, moment, predicate, line)
        hold_rule(d, [slug] if held else [])
        return d, server
    return make


def _events(run_dir):
    return read_events(run_dir / "transcript.jsonl")[0]


def _engine_notes(events):
    """Every note the engine appended, in order."""
    return [e["payload"]["text"] for e in events if e["type"] == "user_injection"
            and e["payload"].get("source") == "engine"]


def _signal(routine_dir, signal: str, slug: str) -> None:
    """What the web layer writes when the user binds or unbinds a rule on a live run."""
    atomic_write_json(routine_dir / "runs" / TS / "control.json",
                      {signal: {"slugs": [slug], "ts": f"{signal}-1"}})


def test_an_observation_assist_rides_the_second_failure_and_no_later_one(held, scripted):
    """It costs no turn: it is appended to the observation the run was getting anyway, on the
    second failure of the same call, where a run changes route or starts working around a wall. It
    says where the rest of the rule is and is said once per run."""
    d, server = held(*REPEATED)
    ep = scripted([FAIL, FAIL, FAIL, write_file("state/a.txt"), finish()])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    shown = prompt_text(ep)
    assert "[RULE fix-the-cause — the same call has now failed twice this run]" in shown
    assert "change route now" in shown and "read_rule name=fix-the-cause" in shown
    assert shown.count("[RULE fix-the-cause") == 1
    first = next(e for e in _events(run_dir) if e["type"] == "observation")
    assert "[RULE" not in json.dumps(first)
    assert assist_stats.read(d)["fix-the-cause/m"]["fires"] == 1


def test_a_boundary_assist_answers_the_user_speaking_to_a_run_in_flight(held, scripted):
    """A message that waited before the run is its task, not an intervention in it; one that
    arrives while it works brings the note at the next boundary, once."""
    d, server = held("fix-the-cause", "boundary", "user-corrected", "name the intention")

    def correcting():
        # lands AFTER this turn's drain, so the NEXT boundary delivers it
        file_message(d, "actually, always use the short form", via="web")
        return write_file("state/a.txt")

    ep = scripted([correcting, write_file("state/b.txt"), finish()])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    [note] = _engine_notes(_events(run_dir))
    assert "[RULE fix-the-cause — the user just said something to this run]" in note
    assert "name the intention" in prompt_text(ep)


def test_the_message_that_opens_a_resumed_leg_is_its_task_not_a_correction(held, scripted):
    """Every later reply of a conversation is a resumed leg opened by the user's message. Read as
    an intervention, the correction line would fire on every reply; a message sent while the leg
    works still brings it."""
    d, server = held("fix-the-cause", "boundary", "user-corrected", "name the intention")
    scripted([write_file("state/a.txt"), finish(summary="first reply")])
    assert run_routine(d, server, run_ts=TS)[0] == "ok"
    atomic_write_json(d / "inbox" / "msg-1.json", {"text": "now do b", "via": "web-converse"})

    def corrected_in_flight():
        file_message(d, "no — use the short form", via="web")
        return write_file("state/b.txt")

    ep = scripted([corrected_in_flight, write_file("state/c.txt"), finish(summary="second reply")])
    status, run_dir = run_routine(d, server, run_ts=TS, resume_from=TS)
    assert status == "ok"
    first_prompt = json.dumps(ep.calls[0]["messages"], ensure_ascii=False)
    assert "now do b" in first_prompt and "[RULE fix-the-cause" not in first_prompt
    assert len([n for n in _engine_notes(_events(run_dir)) if "[RULE" in n]) == 1


def test_an_unbound_rule_stops_assisting_the_live_run(held, scripted):
    """Its assists are part of the rule: left in force they would go on holding actions and
    deferring the finish of a run it no longer binds."""
    d, server = held(*REPEATED)

    def fail_then_unbind():
        _signal(d, "drop_rules", "fix-the-cause")
        return FAIL

    ep = scripted([fail_then_unbind, FAIL, write_file("state/a.txt"), finish()])
    assert run_routine(d, server, run_ts=TS)[0] == "ok"
    shown = prompt_text(ep)
    assert "UNBOUND the general rule(s) 'fix-the-cause'" in shown
    assert "change route now" not in shown


def test_a_rule_bound_mid_run_brings_its_assists(held, scripted):
    """The rule's prose reaches the live run as a note, and its assists reach it with the prose."""
    d, server = held(*REPEATED, held=False)

    def fail_then_bind():
        _signal(d, "add_rules", "fix-the-cause")
        return FAIL

    ep = scripted([fail_then_bind, FAIL, write_file("state/a.txt"), finish()])
    assert run_routine(d, server, run_ts=TS)[0] == "ok"
    shown = prompt_text(ep)
    assert "the user bound the general rule 'fix-the-cause'" in shown
    assert "[RULE fix-the-cause — the same call has now failed twice this run]" in shown


def test_a_routine_that_does_not_hold_the_rule_is_untouched(held, scripted):
    """The rule is in the library and nothing of it reaches the run, its tally included."""
    d, server = held(*REPEATED, held=False)
    ep = scripted([FAIL, FAIL, write_file("state/a.txt"), finish()])
    assert run_routine(d, server, run_ts=TS)[0] == "ok"
    assert "[RULE" not in prompt_text(ep)
    assert not assist_stats.state_path(d).exists()


def test_a_pre_finish_assist_defers_the_finish_exactly_once(held, scripted):
    """A line surfaced as the run ends is one nobody can act on, so this moment costs a turn."""
    d, server = held("visual-check", "pre-finish", "rendered-output-unseen",
                     "look at the page rendered before you finish")
    ep = scripted([write_file("artifacts/report.html"), finish(), finish()])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    deferred = [e for e in _events(run_dir) if e["type"] == "observation"
                and e["payload"].get("assist")]
    assert len(deferred) == 1
    assert "look at the page rendered" in prompt_text(ep)


def test_a_check_that_raises_never_fails_a_turn(held, scripted, monkeypatch):
    """A library document names a check; one that blows up is inert, because the run's work is not
    the layer's to lose."""
    def boom(_situation):
        raise RuntimeError("predicate exploded")

    monkeypatch.setitem(predicates.PREDICATES, "repeated-failure", predicates.Predicate(
        moment="observation", check=boom, describes="d"))
    d, server = held(*REPEATED)
    ep = scripted([FAIL, FAIL, write_file("state/a.txt"), finish()])
    assert run_routine(d, server, run_ts=TS)[0] == "ok"
    assert "[RULE" not in prompt_text(ep)


def test_a_turn_a_denial_cost_brings_the_request_line_on_the_next_action(held, scripted):
    """The refusal happens where an action is validated, before anything is observed; the line
    belongs on the action the run chooses instead."""
    d, server = held("ask-policy", "observation", "capability-denied", "file the request now")
    permissions = server.libraries_home / "permissions"
    permissions.mkdir(parents=True, exist_ok=True)
    (permissions / "shell.md").write_text(
        "---\ntags: [a, b, c]\nrequires:\n  actions: [shell]\n---\n"
        "# permission: shell — x\nbody\n", encoding="utf-8")
    ep = scripted([{"say": "s", "kind": "shell", "command": "ls"}, write_file("state/a.txt"),
                   finish()])
    assert run_routine(d, server, run_ts=TS)[0] == "ok"
    assert "file the request now" in prompt_text(ep)
