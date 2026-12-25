"""The run's grant overlay lasts the whole RUN (engine/asks/grantoverlay.py): an allow-now granted in
one leg still holds in a resumed leg of the same run — a conversation's next reply — with no new
answer, a spent once-grant stays spent, and a new run starts empty."""

from __future__ import annotations

from types import SimpleNamespace

from request_loops import TS, _reserve_discord
from rsched.core.paths import atomic_write_json
from rsched.engine.asks import grantoverlay
from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events
from scripted_endpoint import finish
from scripted_run import _server

POST = {"say": "post it", "kind": "util", "name": "discord", "args": ["send", "hi"]}


def _util_obs(run_dir):
    events = read_events(run_dir / "transcript.jsonl")[0]
    return [e["payload"] for e in events
            if e["type"] == "observation" and e["payload"].get("kind") == "util"]


def test_an_allow_now_holds_in_a_resumed_leg_of_the_same_run(make_routine, scripted):
    """Leg 1 consumes an allow-now for a reserved util; leg 2 RESUMES that run with no answer
    file left, and the util still dispatches instead of being denied."""
    d = make_routine(slug="overlayresume", budgets={"ask_timeout_min": 1})
    server = _server(d)
    _reserve_discord(server)
    atomic_write_json(d / "questions" / "pending" / "q-1.json",
                      {"qid": "q-1", "question": "May I post to Discord?", "options": [],
                       "asked": "20260728-070000", "mode": "deferred", "type": "request",
                       "request": ["util:discord"]})
    atomic_write_json(d / "inbox" / "answer-q-1.json",
                      {"qid": "q-1", "decision": "allow_now", "text": "allow now",
                       "source": "web"})
    scripted([POST, finish()])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    assert not list((d / "inbox").glob("answer-*.json"))       # consumed by leg 1

    scripted([POST, finish()])
    status, run_dir = run_routine(d, server, run_ts=TS, resume_from=TS)
    assert status == "ok"
    dispatched = [o for o in _util_obs(run_dir) if o.get("missing") is True]
    assert len(dispatched) == 2, _util_obs(run_dir)             # leg 2's call ran too


def test_a_new_run_starts_with_an_empty_overlay(tmp_path):
    """The file lives in the run's own dir: another run's dir has none, so nothing carries."""
    def ctx(run):
        return SimpleNamespace(run_dir=tmp_path / "runs" / run, granted_now=set(),
                               denied_now=set(), granted_once=set(), grant_args={})
    first = ctx("a")
    first.run_dir.mkdir(parents=True)
    first.granted_now |= {"fs-read:/refs", "util:discord"}
    first.denied_now.add("util:usenet")
    grantoverlay.save(first)

    again = ctx("a")
    grantoverlay.restore(again)
    assert again.granted_now == {"fs-read:/refs", "util:discord"}
    assert again.denied_now == {"util:usenet"}

    fresh = ctx("b")
    grantoverlay.restore(fresh)
    assert fresh.granted_now == set() and fresh.denied_now == set()


def test_a_spent_once_grant_stays_spent_across_legs(tmp_path):
    """Spending removes a once-grant from both sets before the save, so a resumed leg never
    sees it again; an unspent one comes back still once-armed."""
    run_dir = tmp_path / "runs" / "a"
    run_dir.mkdir(parents=True)
    ctx = SimpleNamespace(run_dir=run_dir, granted_now={"fs-read:/left"},
                          denied_now=set(), granted_once={"fs-read:/left"}, grant_args={})
    grantoverlay.save(ctx)
    back = SimpleNamespace(run_dir=run_dir, granted_now=set(), denied_now=set(),
                           granted_once=set(), grant_args={})
    grantoverlay.restore(back)
    assert back.granted_once == {"fs-read:/left"}
    back.granted_once.clear()
    back.granted_now.clear()                                    # the spend
    grantoverlay.save(back)
    again = SimpleNamespace(run_dir=run_dir, granted_now=set(), denied_now=set(),
                            granted_once=set(), grant_args={})
    grantoverlay.restore(again)
    assert again.granted_now == set() and again.granted_once == set()
