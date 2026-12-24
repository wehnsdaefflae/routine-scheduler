"""OBLIGATIONS (engine/goals/obligations.py) and the owed-work watch (daemon/watches/owed_watch.py)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from helpers import server_for, transcript_events
from rsched.core.paths import atomic_write_json
from rsched.daemon.watches.owed_watch import OwedWatch
from rsched.engine.goals import obligations
from rsched.engine.loop.runtime import run_routine
from rsched.hooks import store as hookstore
from rsched.messages import pending
from rsched.messages.reports import ledger
from scripted_endpoint import finish
from servers import authed_client, seeded_server

TS1, TS2 = "20261008-120000", "20261009-120000"
APPROVAL = "You fix all of that"


def _deferred_answer(d, text=APPROVAL):
    qid = "q-20261007-090000-1"
    atomic_write_json(d / "questions" / "pending" / f"{qid}.json",
                      {"qid": qid, "question": "Shall I update your profile?", "mode": "deferred"})
    atomic_write_json(d / "inbox" / f"answer-{qid}.json", {"qid": qid, "text": text})


def _goal(goals):
    return {"say": "Taking on what they approved.", "kind": "goal", "verb": "set", "goals": goals}


def test_an_approval_answered_between_runs_is_carried_until_a_run_meets_it(make_routine,
                                                                          scripted):
    d = make_routine(slug="radar")
    (d / "questions" / "pending").mkdir(parents=True)
    _deferred_answer(d)
    scripted([_goal([{"text": "the profile is updated as approved", "quote": APPROVAL}]),
              {**finish(), "accounting": ["b1 unmet: the profile text is not written yet"]}])
    assert run_routine(d, server_for(d), run_ts=TS1)[0] == "ok"
    answer = next(e for e in transcript_events(d / "runs" / TS1) if e["type"] == "answer")
    assert answer["payload"]["text"] == APPROVAL and answer["payload"]["source"] == "deferred"
    [owed] = obligations.load(d)
    assert owed["id"] == "b1" and owed["quote"] == APPROVAL
    assert owed["remains"] == "the profile text is not written yet"

    # the NEXT run starts with it and must answer for it — a finish that skips it is deferred
    look = {"say": "Reading the recipe.", "kind": "read_file", "path": "main.md"}
    scripted([look, finish(), {**finish(), "accounting": ["b1 unmet: still not written"]}])
    assert run_routine(d, server_for(d), run_ts=TS2)[0] == "ok"
    deferred = [e for e in transcript_events(d / "runs" / TS2)
                if e["type"] == "observation" and e["payload"].get("kind") == "finish"
                and e["payload"].get("rejected")]
    assert deferred and "b1" in json.dumps(deferred[0]["payload"])
    assert obligations.load(d)[0]["since"] == owed["since"]      # the day it was first owed


def test_a_run_cannot_close_an_obligation_by_editing_the_file(make_routine, scripted):
    d = make_routine(slug="sealed")
    scripted([{"say": "Clearing it.", "kind": "write_file", "path": "state/obligations.json",
               "content": {"open": []}}, finish()])
    run_routine(d, server_for(d), run_ts=TS1)
    obs = next(e["payload"] for e in transcript_events(d / "runs" / TS1)
               if e["type"] == "observation" and e["payload"].get("kind") == "write_file")
    assert "engine's record of what a person asked" in json.dumps(obs)


def test_owed_work_past_a_week_reaches_the_operator(tmp_path, make_routine):
    server = seeded_server(tmp_path)
    home = server.routines_home
    d = make_routine(slug="radar")
    old = (datetime.now(UTC) - timedelta(days=10)).date().isoformat()
    atomic_write_json(d / obligations.FILE, {"open": [
        {"id": "b1", "text": "the profile is updated", "quote": APPROVAL, "since": old,
         "remains": "not written"}]})
    make_routine(slug="scheduler-builder")
    ledger.file_report(home, routine="radar", run_id="radar:1",
                        title="Nobody owns deploying the kit")
    # AGE IT IN BOTH STORES. Since D152 step 9 the report read comes from the hook stream
    # (`messages/reports/ledger.py`) and `reports.jsonl` is its projection, so back-dating the ledger
    # alone leaves the row today's age everywhere the watch looks. The ledger is back-dated too
    # because this test's later assertions read that file directly.
    ledger_file = ledger.reports_path(home)
    stream = hookstore.hooks_path(home)
    rows = [json.loads(x) for x in ledger_file.read_text().splitlines()]
    rows[0]["ts"] = f"{old}T08:00:00+00:00"
    ledger_file.write_text("".join(json.dumps(r) + "\n" for r in rows))
    hooks = [json.loads(x) for x in stream.read_text().splitlines()]
    hooks[0]["ts"] = f"{old}T08:00:00+00:00"
    stream.write_text("".join(json.dumps(h) + "\n" for h in hooks))

    OwedWatch(server).check(datetime.now(UTC).date())
    events = [json.loads(x) for x in (home / ".control" / "health-events.jsonl").read_text()
              .splitlines()]
    [ev] = [e for e in events if e["event"] == "obligation_overdue"]
    assert ev["routine"] == "radar" and "b1 open 10 days" in ev["detail"]
    [rec] = pending.load_all(home)
    assert rec["kind"] == "unowned-report" and rec["fields"]["report"] == rows[0]["id"]
    assert rec["fields"]["suggest"][:2] == ["radar", "scheduler-builder"]

    with authed_client(server) as c:
        r = c.post(f"/api/pending-creations/{rec['id']}/materialize",
                   json={"choice": "route", "to": "scheduler-builder"})
        assert r.status_code == 200, r.text
    folded = [json.loads(x) for x in ledger_file.read_text().splitlines()]
    assert any(x.get("event") == "superseded" and x.get("to") == "scheduler-builder"
               for x in folded)
    assert list((home / "scheduler-builder" / "inbox").glob("*rep-*.json"))
    # owned now: the next sweep files nothing new for it
    OwedWatch(server).check(datetime.now(UTC).date())
    assert pending.load_all(home) == []


def test_the_daily_check_also_checks_decision_proofs(tmp_path, make_routine):
    """D220: an answered decision whose authorized work never landed is owed work of exactly
    this watch's kind, so the proof sweep runs here — and a proof nobody checks is the promise
    this decision exists to replace."""
    from rsched.messages import proofs

    server = seeded_server(tmp_path)
    d = make_routine(slug="subject")
    proof = {"a: raise it": {"predicate": "config_patch_live", "reads": "routine.yaml",
                             "category": "operator_act"}}
    atomic_write_json(d / "questions" / "answered" / "q-1.json",
                      {"qid": "q-1", "question": "Raise the budget?", "answered": True,
                       "answer": "a: raise it", "options": list(proof),
                       "config_patch": {"budgets": {"max_turns": 9999}},
                       "proof": proofs.answered(proofs.filed(proof), "a: raise it")})

    OwedWatch(server).check(datetime.now(UTC).date())

    record = json.loads((d / "questions" / "answered" / "q-1.json").read_text(encoding="utf-8"))
    # the patch is NOT live in that routine's config, and he was the one who had to apply it
    assert record["proof"]["a: raise it"]["state"] == proofs.NEGATIVE
    assert proofs.unproven(record) is True
    assert proofs.state_of(record) == proofs.NEGATIVE


def test_what_is_owed_is_committed_with_the_run_and_never_restamped(make_routine, scripted):
    """The file is saved before the run-end autocommit, so the repo is clean after the run that
    left a goal owed, and a run that changes nothing owed does not rewrite it — a fresh stamp
    alone was a dirty working tree after every run of every routine."""
    from rsched.git import libgit

    d = make_routine(slug="owing")
    libgit.init_repo(d, first_commit="init", push_hook=False)
    (d / "questions" / "pending").mkdir(parents=True)
    _deferred_answer(d)
    unmet = {**finish(), "accounting": ["b1 unmet: the profile text is not written yet"]}
    scripted([_goal([{"text": "the profile is updated as approved", "quote": APPROVAL}]), unmet])
    run_routine(d, server_for(d), run_ts=TS1)
    assert libgit.git(d, "status", "--porcelain", "--", "state").stdout == ""
    stamp = json.loads((d / "state" / "obligations.json").read_text())["updated"]

    scripted([{"say": "Reading the recipe.", "kind": "read_file", "path": "main.md"}, unmet])
    assert run_routine(d, server_for(d), run_ts=TS2)[0] == "ok"
    assert json.loads((d / "state" / "obligations.json").read_text())["updated"] == stamp
    assert libgit.git(d, "status", "--porcelain", "--", "state").stdout == ""
