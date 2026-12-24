"""D340 — a tool's own USAGE REFUSAL does not cost the run a turn. The operator's ruling, on a measured tax of 112 refused calls across 87 transcripts and 20 utils: "the engine hands the usage block back and lets the run retry once inside the same turn". The refusal already teaches the correct call, so charging for the correction bills the run for knowledge it was handed; these guards pin the credit, the three cases that must NOT earn it, and that the run is TOLD."""

from __future__ import annotations

from helpers import server_for
from rsched.engine.actions.chain import grant_retry_credit, spend_retry_credit
from rsched.engine.loop.runtime import run_routine
from rsched.engine.observations.exitgate import is_usage_refusal
from rsched.engine.observations.observations import render_observation
from rsched.runs.transcript import read_events
from scripted_endpoint import finish, write_file

TS = "20261212-150000"

#: A script that refuses a bad call the way every util is contracted to: its usage on stderr,
#: exit 2. It declares NO informational exit, so its 2 means "you called me wrongly".
REFUSER = '''"""refuser — refuse a bad call.
usage: refuser --stamp S
net: none
fs: roots
secrets: (none)
tags: test
"""
print("running")
'''

#: The same script DECLARING 2 as informational — a detached gate answering "armed". Its exit 2
#: is an ANSWER carrying a usage block, never a refusal, so it must earn no credit.
POLLER = REFUSER.replace("usage: refuser --stamp S",
                         "usage: poller --stamp S\ninformational-exits: 2")


def _script(routine_dir, name, body):
    (routine_dir / "scripts").mkdir(exist_ok=True)
    (routine_dir / "scripts" / f"{name}.py").write_text(body, encoding="utf-8")


def call(name="refuser"):
    return {"say": "Calling the script.", "kind": "script", "name": name, "args": ["--bad"]}


def _run(make_routine, scripted, monkeypatch, *, name="refuser", body=REFUSER, exit_code=2,
         replies=None):
    """A routine whose script call comes back `exit_code`, then one more action, then a finish.
    Returns the run's `assistant_action` events in order."""
    d = make_routine(slug=f"freeretry{name}")
    _script(d, name, body)
    monkeypatch.setattr("rsched.execution.scripts.run_script",
                        lambda rd, nm, args, **kw: (exit_code, "", "usage: wrong call"))
    scripted(replies or [call(name), write_file("state/after.txt"), finish()])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok", status
    events, _ = read_events(run_dir / "transcript.jsonl")
    return [e for e in events if e["type"] == "assistant_action"], run_dir


# --- the credit, end to end -----------------------------------------------------------------

def test_the_correction_after_a_usage_refusal_lands_on_the_same_turn(
        make_routine, scripted, monkeypatch):
    """The ruling's own proof predicate: in a live transcript, the turn index does not advance
    between the refusal and the corrected call. The run spends no turn on knowledge the tool
    just handed it."""
    turns, _ = _run(make_routine, scripted, monkeypatch)
    assert [t["payload"]["kind"] for t in turns] == ["script", "write_file", "finish"]
    assert turns[0]["turn"] == 1
    assert turns[1]["turn"] == 1, "the retry after a usage refusal must not advance the turn"
    assert turns[2]["turn"] == 2, "and the turn after it is charged as usual"


def test_the_run_is_told_the_retry_is_free(make_routine, scripted, monkeypatch):
    """An uncharged turn the run does not know about buys nothing: it would still believe the
    turn was lost. The observation says so beside the usage block it must act on."""
    _turns, run_dir = _run(make_routine, scripted, monkeypatch)
    events, _ = read_events(run_dir / "transcript.jsonl")
    obs = [e for e in events if e["type"] == "observation"
           and e["payload"].get("kind") == "script"]
    assert len(obs) == 1
    assert obs[0]["payload"].get("retry_free") is True
    # …and the WORDS the run reads, off the renderer that writes its message (the recorded
    # event carries the field, not the prose, so asserting the field alone proves nothing a
    # run can act on).
    text, _defect = render_observation(obs[0]["payload"])
    assert "[free retry]" in text and "NO TURN" in text
    assert "[usage]" in text, "the correct call must still be in front of the run"
    plain, _d = render_observation({**obs[0]["payload"], "retry_free": False})
    assert "[free retry]" not in plain


def test_only_one_action_is_free_per_refusal(make_routine, scripted, monkeypatch):
    """The credit is ONE, never cumulative — otherwise a run could buy turns by calling a util
    wrongly on purpose. The action after the free one is charged."""
    turns, _ = _run(make_routine, scripted, monkeypatch,
                    replies=[call(), write_file("state/a.txt"), write_file("state/b.txt"),
                             finish()])
    assert [t["turn"] for t in turns] == [1, 1, 2, 3]


# --- what must NOT earn it ------------------------------------------------------------------

def test_a_declared_informational_exit_two_is_an_answer_not_a_refusal(
        make_routine, scripted, monkeypatch):
    """A detached gate's `--detach` answers "armed" with exit 2 AND carries its usage block.
    That is the tool answering, so it earns no credit: the run read a result and must pay for
    the turn that read it."""
    turns, _ = _run(make_routine, scripted, monkeypatch, name="poller", body=POLLER)
    assert [t["turn"] for t in turns] == [1, 2, 3]


def test_an_ordinary_failure_earns_no_credit(make_routine, scripted, monkeypatch):
    """Exit 1 is the call failing, not the call being refused — nothing was taught, so there is
    nothing to retry for free."""
    turns, _ = _run(make_routine, scripted, monkeypatch, exit_code=1)
    assert [t["turn"] for t in turns] == [1, 2, 3]


# --- the predicate's own edges --------------------------------------------------------------

def test_a_refusal_that_teaches_nothing_is_not_one(make_routine):
    """Without the usage block there is no correct call to emit, so re-emitting at once would
    be a guess. The engine charges for the turn the run must spend reading the tool instead."""
    d = make_routine(slug="freeretrynousage")
    ctx = type("C", (), {"server": server_for(d), "routine": type("R", (), {"dir": d})()})()
    assert not is_usage_refusal(ctx, {"kind": "script", "name": "nope", "exit": 2})
    assert not is_usage_refusal(
        ctx, {"kind": "read_file", "name": None, "exit": 2, "usage": "u"})


def test_the_credit_is_spent_once_and_only_by_a_landing(make_routine):
    """The two halves in isolation: a grant sets exactly one credit, the first spend takes it,
    and a second spend finds nothing — the loop's `_land` asks this per action."""
    d = make_routine(slug="freeretrycredit")
    loop = type("L", (), {})()
    loop.ctx = type("C", (), {"retry_credit": 0})()
    assert spend_retry_credit(loop) is False
    loop.ctx.retry_credit = 1
    assert spend_retry_credit(loop) is True
    assert spend_retry_credit(loop) is False
    assert grant_retry_credit(
        type("L2", (), {"ctx": type("C2", (), {
            "server": server_for(d), "routine": type("R2", (), {"dir": d})()})()})(),
        {"kind": "script", "name": "absent", "exit": 1, "usage": "u"}) is False
