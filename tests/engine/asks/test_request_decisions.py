"""An access request end to end: allow or deny, now or once, answered while the run waits, while it
works on, or before the next run starts."""

from __future__ import annotations

import threading
import time

from request_loops import (
    TS,
    answer_when_asked,
    reserve_discord,
)
from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events
from scripted_endpoint import finish
from scripted_run import scripted_server

# ------------------------------------------------------------------ the decision flows


def test_blocking_request_allow_now_unlocks_a_reserved_util(make_routine, scripted):
    """allow_now: the decision seeds the run overlay and rebuilds the live policy — the
    very next turn may CALL the just-granted reserved util (here it reaches dispatch and
    reports missing, since the test library is empty — a denial would have been a schema
    correction instead). Nothing is persisted."""
    d = make_routine(slug="reqallow", budgets={"ask_timeout_min": 1})
    server = scripted_server(d)
    reserve_discord(server)
    t = answer_when_asked(d, {"decision": "allow_now", "text": "allow now"})
    scripted([
        {"say": "need the channel", "kind": "ask_user", "mode": "blocking",
         "request": "util:discord", "question": "May I post the digest to Discord?",
         "default": "publish to state/report.md only"},
        {"say": "post it", "kind": "util", "name": "discord", "args": ["send", "hi"]},
        finish(),
    ])
    status, run_dir = run_routine(d, server, run_ts=TS)
    t.join()
    assert status == "ok"
    events = read_events(run_dir / "transcript.jsonl")[0]
    ask_obs = next(e for e in events if e["type"] == "observation"
                   and e["payload"].get("kind") == "ask_user")
    assert ask_obs["payload"]["decision"] == "allow_now"
    assert "THIS RUN" in ask_obs["payload"]["result"]
    util_obs = next(e for e in events if e["type"] == "observation"
                    and e["payload"].get("kind") == "util")
    assert util_obs["payload"].get("missing") is True     # dispatched, not denied
    import yaml as _yaml
    assert not (_yaml.safe_load((d / "routine.yaml").read_text()).get("grants"))
    assert not (_yaml.safe_load((d / "routine.yaml").read_text())
                .get("capabilities") or {}).get("utils")


def test_blocking_request_allow_once_spends_on_the_next_matching_dispatch(make_routine,
                                                                          scripted):
    """An allow-once unlocks the gated kind for exactly one dispatched use: the first schedule_run
    arms its one-shot, the second is corrected inside the schema-retry cycle and never becomes a
    turn."""
    d = make_routine(slug="reqonce", budgets={"ask_timeout_min": 1})
    server = scripted_server(d)
    t = answer_when_asked(d, {"decision": "allow_once", "text": "allow once"})
    scripted([
        {"say": "need a one-shot", "kind": "ask_user", "mode": "blocking",
         "request": "action:schedule_run", "question": "May I arm a follow-up run?",
         "default": "note the need in the summary"},
        {"say": "arm it", "kind": "schedule_run", "target": "reqonce",
         "fire_at": "+3d", "reason": "follow up on the digest"},
        {"say": "arm another", "kind": "schedule_run", "target": "reqonce",
         "fire_at": "+5d", "reason": "and again"},
        finish(),
    ])
    status, run_dir = run_routine(d, server, run_ts=TS)
    t.join()
    assert status == "ok"
    events = read_events(run_dir / "transcript.jsonl")[0]
    ask_obs = next(e for e in events if e["type"] == "observation"
                   and e["payload"].get("kind") == "ask_user")
    assert ask_obs["payload"]["decision"] == "allow_once"
    assert "ONE action" in ask_obs["payload"]["result"]
    armed = [e for e in events if e["type"] == "observation"
             and e["payload"].get("kind") == "schedule_run"]
    assert len(armed) == 1                      # the second attempt never became a turn
    schema_errors = [e["payload"]["message"] for e in events if e["type"] == "error"
                     and e["payload"].get("where") == "schema"]
    assert any("switched OFF" in m for m in schema_errors)   # revoked → gated again
    import yaml as _yaml
    persisted = (_yaml.safe_load((d / "routine.yaml").read_text())
                 .get("capabilities") or {}).get("actions") or []
    assert "schedule_run" not in persisted       # nothing persisted


def test_a_missing_util_does_not_spend_a_once_grant(make_routine, scripted):
    """The grant is spent by USE, not by attempt: a dispatched call the handler bounced
    (here: the util does not exist in the test library) leaves the once-grant armed, so
    the retry is still permitted."""
    d = make_routine(slug="reqoncemiss", budgets={"ask_timeout_min": 1})
    server = scripted_server(d)
    reserve_discord(server)
    t = answer_when_asked(d, {"decision": "allow_once", "text": "allow once"})
    scripted([
        {"say": "need the channel", "kind": "ask_user", "mode": "blocking",
         "request": "util:discord", "question": "May I post once?",
         "default": "skip the post"},
        {"say": "post it", "kind": "util", "name": "discord", "args": ["send", "hi"]},
        {"say": "retry", "kind": "util", "name": "discord", "args": ["send", "hi again"]},
        finish(),
    ])
    status, run_dir = run_routine(d, server, run_ts=TS)
    t.join()
    assert status == "ok"
    events = read_events(run_dir / "transcript.jsonl")[0]
    calls = [e for e in events if e["type"] == "observation"
             and e["payload"].get("kind") == "util"]
    assert len(calls) == 2                       # both dispatched — neither was denied
    assert all(c["payload"].get("missing") for c in calls)


def test_blocking_request_deny_now_keeps_the_gate_shut(make_routine, scripted):
    """deny_now: the util attempt after the decision is corrected inside the schema-retry
    cycle with the do-not-re-request wording — it never becomes a turn."""
    d = make_routine(slug="reqdeny", budgets={"ask_timeout_min": 1})
    server = scripted_server(d)
    reserve_discord(server)
    t = answer_when_asked(d, {"decision": "deny_now", "text": "deny now"})
    scripted([
        {"say": "need the channel", "kind": "ask_user", "mode": "blocking",
         "request": "util:discord", "question": "May I post to Discord?",
         "default": "work without it"},
        {"say": "try anyway", "kind": "util", "name": "discord", "args": ["send", "hi"]},
        finish(),
    ])
    status, run_dir = run_routine(d, server, run_ts=TS)
    t.join()
    assert status == "ok"
    events = read_events(run_dir / "transcript.jsonl")[0]
    schema_errors = [e for e in events if e["type"] == "error"
                     and e["payload"].get("where") == "schema"]
    assert any("THIS RUN" in e["payload"]["message"] for e in schema_errors)
    assert not any(e["type"] == "observation" and e["payload"].get("kind") == "util"
                   for e in events)


def test_free_text_on_a_request_is_held_then_a_decision_settles(make_routine, scripted):
    """A reply that is not one of the typed decisions is held as a delayed user message and the
    question stays open; only a decision settles the request."""
    d = make_routine(slug="reqhold", budgets={"ask_timeout_min": 1})
    server = scripted_server(d)
    reserve_discord(server)

    def two_phase():
        deadline = time.time() + 5
        rec = None
        while time.time() < deadline:
            recs = list((d / "questions" / "pending").glob("*.json"))
            if recs:
                rec = read_json(recs[0])
                break
            time.sleep(0.02)
        assert rec is not None
        atomic_write_json(d / "inbox" / f"answer-{rec['qid']}.json",
                          {"qid": rec["qid"], "text": "hm, why though?", "source": "web"})
        # wait until the engine HOLDS it (consumes the file), then decide properly
        deadline = time.time() + 5
        while time.time() < deadline:
            if not (d / "inbox" / f"answer-{rec['qid']}.json").exists():
                break
            time.sleep(0.02)
        atomic_write_json(d / "inbox" / f"answer-{rec['qid']}.json",
                          {"qid": rec["qid"], "decision": "deny_now", "text": "deny now",
                           "source": "web"})

    t = threading.Thread(target=two_phase)
    t.start()
    scripted([
        {"say": "need it", "kind": "ask_user", "mode": "blocking",
         "request": "util:discord", "question": "May I?", "default": "skip it"},
        finish(),
    ])
    status, run_dir = run_routine(d, server, run_ts=TS)
    t.join()
    assert status == "ok"
    events = read_events(run_dir / "transcript.jsonl")[0]
    held = [e for e in events if e["type"] == "answer" and e["payload"].get("held")]
    assert held and held[0]["payload"]["text"] == "hm, why though?"
    ask_obs = next(e for e in events if e["type"] == "observation"
                   and e["payload"].get("kind") == "ask_user")
    assert ask_obs["payload"].get("decision") == "deny_now"


def test_web_decision_mid_run_bridges_into_the_live_overlay(make_routine, scripted,
                                                            tmp_path, monkeypatch):
    """A deferred request answered on the Decisions page while the run is live grants the running
    run: a file action and the next util's jail both reach the folder, where the answer's "usable
    now" alone would leave them refused until the next run."""
    from rsched.engine.actions import utilcall as utilcall_mod
    from rsched.utils import calltree

    target = tmp_path / "granted-target"
    target.mkdir()
    policies = []
    monkeypatch.setattr(utilcall_mod.utils_run, "run_util",
                        lambda home, name, args, timeout=0, policy=None, extra_secrets=None,
                        **_kw: (policies.append(policy) or (0, "ran", "")))
    monkeypatch.setattr(utilcall_mod.library, "exists", lambda home, name: True)
    monkeypatch.setattr(calltree, "util_needs",
                        lambda home, name: calltree.UtilNeeds(set(), False, set(), True, ()))
    d = make_routine(slug="livegrant")
    qid = f"q-{TS}-2"
    scripted([
        {"say": "try before the grant", "kind": "write_file",
         "path": str(target / "before.txt"), "content": "x"},
        {"say": "ask for the root", "kind": "ask_user", "mode": "deferred",
         "question": "May I write the media library?", "request": f"fs-write:{target}"},
        # the user clicks allow-forever on the Decisions page while the run is LIVE —
        # the web layer persists config at click time (not emulated here: the ENGINE
        # must not depend on it) and files exactly this answer shape into the inbox
        {"say": "the web's answer file lands", "kind": "write_file",
         "path": f"inbox/answer-{qid}.json",
         "content": {"qid": qid, "decision": "allow_forever", "source": "web",
                     "text": "allowed permanently — recorded in the routine's config "
                             "(and usable now)", "ts": "2026-07-29T07:01:00+00:00"}},
        {"say": "try after the grant", "kind": "write_file",
         "path": str(target / "after.txt"), "content": "it works now"},
        {"say": "the sandbox too", "kind": "util", "name": "frob", "args": []},
        finish(),
    ])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"
    # before the decision: rejected (outside every root); after: written
    assert not (target / "before.txt").exists()
    assert (target / "after.txt").read_text(encoding="utf-8") == "it works now"
    events = read_events(run_dir / "transcript.jsonl")[0]
    before = next(e for e in events if e["type"] == "observation"
                  and e["payload"].get("kind") == "write_file")
    assert before["payload"].get("error")
    # the very next util call's sandbox already carries the granted root
    assert policies and any(target in (p.write_roots or ()) for p in policies)
    # the bridge carries the RUNTIME grant only — the engine never writes config
    import yaml as _yaml
    raw = _yaml.safe_load((d / "routine.yaml").read_text())
    assert str(target) not in str(raw.get("fs_write_roots") or [])


def test_deferred_decision_applies_at_next_boot(make_routine, scripted):
    """An allow-now decided on the Decisions page between runs grants exactly the next
    run: the boot consumes the answer file, seeds the overlay BEFORE the prompt is
    composed, and the reserved util dispatches without a denial."""
    d = make_routine(slug="reqboot", budgets={"ask_timeout_min": 1})
    server = scripted_server(d)
    reserve_discord(server)
    pending = d / "questions" / "pending"
    pending.mkdir(parents=True)
    atomic_write_json(pending / "q-1.json",
                      {"qid": "q-1", "question": "May I post to Discord?", "options": [],
                       "asked": "20260728-070000", "mode": "deferred", "type": "request",
                       "request": ["util:discord"]})
    atomic_write_json(d / "inbox" / "answer-q-1.json",
                      {"qid": "q-1", "decision": "allow_now", "text": "allow now",
                       "source": "web"})
    scripted([
        {"say": "post it", "kind": "util", "name": "discord", "args": ["send", "hi"]},
        finish(),
    ])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    events = read_events(run_dir / "transcript.jsonl")[0]
    util_obs = next(e for e in events if e["type"] == "observation"
                    and e["payload"].get("kind") == "util")
    assert util_obs["payload"].get("missing") is True     # dispatched, not denied
    assert not list((d / "inbox").glob("answer-*.json"))  # consumed at boot
