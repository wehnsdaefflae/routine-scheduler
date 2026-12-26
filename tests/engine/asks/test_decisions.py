"""One decision record for every kind of question a run asks: filed durably, resolved by a real
answer, kept open by a reply that decides nothing, and continued past on its default when nobody
answers."""

from __future__ import annotations

import threading
import time

import pytest

from helpers import server_for, transcript_events
from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.loop.runtime import run_routine
from scripted_endpoint import finish

TS = "20260708-070000"


def test_open_questions_flags_answered_when_answer_waiting(make_routine):
    from rsched.messages.questions import open_questions

    d = make_routine(slug="answered")
    pending = d / "questions" / "pending"
    pending.mkdir(parents=True)
    atomic_write_json(pending / "q1.json", {"qid": "q1", "question": "Ship it?", "options": []})
    atomic_write_json(pending / "q2.json", {"qid": "q2", "question": "Later?", "options": []})
    # No answers waiting -> neither flagged answered.
    qs = {q["qid"]: q for q in open_questions(d)}
    assert qs["q1"].get("answered") is None and qs["q2"].get("answered") is None
    # An answer for q1 lands in the inbox (answered on the Decisions page, not yet drained
    # by a run) -> q1 shows answered-and-queued, q2 stays open.
    atomic_write_json(d / "inbox" / "answer-q1.json", {"qid": "q1", "text": "yes", "source": "web"})
    qs = {q["qid"]: q for q in open_questions(d)}
    assert qs["q1"]["answered"] is True
    assert qs["q2"].get("answered") is None


# ------------------------------------------------------------------ the decision record


def test_blocking_ask_files_a_durable_record_with_default_and_expiry(make_routine, scripted):
    d = make_routine(slug="blocker", budgets={"ask_timeout_min": 0})
    scripted([
        {"say": "q", "kind": "ask_user", "question": "Ship it? I recommend yes — no costs a day.",
         "mode": "blocking", "options": ["yes", "no"], "default": "hold the release"},
        finish(),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    # timed out → the record survives as an open DEFERRED decision, default intact
    recs = [read_json(p) for p in (d / "questions" / "pending").glob("*.json")]
    assert len(recs) == 1
    rec = recs[0]
    assert rec["mode"] == "deferred" and rec["type"] == "question"
    assert rec["default"] == "hold the release" and rec["options"] == ["yes", "no"]
    # the run CONTINUED on the stated default
    events = transcript_events(run_dir)
    obs = next(e for e in events if e["type"] == "observation" and e["payload"]["kind"] == "ask_user")
    assert obs["payload"]["timed_out"] and obs["payload"]["default"] == "hold the release"
    q = next(e for e in events if e["type"] == "question")
    assert q["payload"]["type"] == "question" and q["payload"]["default"] == "hold the release"


def test_blocking_answer_resolves_the_record(make_routine, scripted):
    d = make_routine(slug="resolved", budgets={"ask_timeout_min": 1})

    def answer_soon():
        deadline = time.time() + 5
        while time.time() < deadline:
            if list((d / "questions" / "pending").glob("*.json")):
                rec = read_json(next(iter((d / "questions" / "pending").glob("*.json"))))
                assert rec["mode"] == "blocking" and rec["expires"]
                atomic_write_json(d / "inbox" / f"answer-{rec['qid']}.json",
                                  {"qid": rec["qid"], "text": "yes", "source": "web"})
                return
            time.sleep(0.02)

    t = threading.Thread(target=answer_soon)
    t.start()
    scripted([
        {"say": "q", "kind": "ask_user", "question": "Go?", "mode": "blocking"},
        finish(),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    t.join()
    assert status == "ok"
    assert not list((d / "questions" / "pending").glob("*.json"))   # resolved, not lingering
    ans = next(e for e in transcript_events(run_dir) if e["type"] == "answer")
    assert ans["payload"]["text"] == "yes" and ans["payload"]["source"] == "web"


def test_util_approval_is_the_same_record_with_its_own_type(make_routine, scripted, tmp_path):
    # write_util + confirm "always" ride the routine's DEFAULT capabilities — no permission
    # doc is needed for the approval gate to fire (docs carry conduct prose, not the gate).
    d = make_routine(slug="approval", budgets={"ask_timeout_min": 0})
    scripted([
        {"say": "new util", "kind": "write_util", "name": "frob",
         "content": '"""frob — test util.\n\nusage: gu frob\ntags: test, demo\nnet: none\nfs: roots\n"""\n'},
        finish(),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    q = next(e for e in transcript_events(run_dir) if e["type"] == "question")
    assert q["payload"]["type"] == "util-approval"
    assert "NOT applied until approved" in q["payload"]["default"]
    rec = read_json(next(iter((d / "questions" / "pending").glob("*.json"))))
    assert rec["type"] == "util-approval"


@pytest.mark.flaky(reruns=2)   # two real threads race a 60s ask window; starves under xdist load
def test_dialog_reply_keeps_the_record_open_and_a_reask_supersedes_it(make_routine, scripted):
    """An intermediate ("ask back") reply is NOT the answer: the record survives as deferred
    while the dialog continues, and the model's re-ask supersedes it — so exactly one open
    decision exists at any time and a real answer resolves everything."""
    d = make_routine(slug="dialog", budgets={"ask_timeout_min": 1})
    seen: dict = {"first": None}

    def driver():
        deadline = time.time() + 180  # must outlive the run's whole ask budget (2×ask_timeout_min); 30s flaked under full-suite load
        while time.time() < deadline:
            recs = [read_json(p) for p in (d / "questions" / "pending").glob("*.json")]
            blocking = [r for r in recs if r.get("mode") == "blocking"]
            if seen["first"] is None and blocking:
                seen["first"] = blocking[0]["qid"]
                atomic_write_json(d / "inbox" / f"answer-{seen['first']}.json",
                                  {"qid": seen["first"], "text": "which options do I have?",
                                   "source": "web", "intermediate": True})
            elif seen["first"] and blocking and blocking[0]["qid"] != seen["first"]:
                atomic_write_json(d / "inbox" / f"answer-{blocking[0]['qid']}.json",
                                  {"qid": blocking[0]["qid"], "text": "yes", "source": "web"})
                return
            time.sleep(0.02)

    t = threading.Thread(target=driver)
    t.start()
    ep = scripted([
        {"say": "q", "kind": "ask_user", "question": "Go?", "mode": "blocking"},
        {"say": "re-ask with options", "kind": "ask_user", "mode": "blocking",
         "question": "Go? Options: yes (ship now) / no (hold)."},
        finish(),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    t.join()
    assert status == "ok"
    events = transcript_events(run_dir)
    first_obs = next(e for e in events if e["type"] == "observation"
                     and e["payload"]["kind"] == "ask_user")
    assert first_obs["payload"].get("dialog") is True
    # the model composed its re-ask with the user's own words in front of it
    assert "which options do I have?" in str(ep.calls[1]["messages"])
    answers = [e["payload"] for e in events if e["type"] == "answer"]
    assert answers[0]["intermediate"] is True and answers[1]["text"] == "yes"
    # the superseded record and the answered one are both gone — nothing lingers
    assert not list((d / "questions" / "pending").glob("*.json"))


def test_a_dialog_reply_reaches_the_model_in_the_users_own_words():
    """An "ask back" on a blocking question is a reply without a decision: the observation carries
    the words, says they are not the answer, and says to ask again."""
    from rsched.engine.observations.render import format_observation

    text = format_observation({"kind": "ask_user", "qid": "q-20260708-070000-3",
                               "mode": "blocking", "dialog": True,
                               "user_message": "which options do I have?"})
    assert "which options do I have?" in text
    assert "NOT the answer" in text and "q-20260708-070000-3" in text
    assert "ask again with ask_user" in text
    assert "filed as deferred" not in text


def test_dialog_reply_survives_a_finish_without_reask(make_routine, scripted):
    """If the model finishes without re-asking after a dialog reply, the decision is NOT
    silently dropped — it stays open as a deferred record for the next run."""
    d = make_routine(slug="dialogdrop", budgets={"ask_timeout_min": 1})

    def driver():
        deadline = time.time() + 180  # must outlive the run's whole ask budget (2×ask_timeout_min); 30s flaked under full-suite load
        while time.time() < deadline:
            recs = [read_json(p) for p in (d / "questions" / "pending").glob("*.json")]
            blocking = [r for r in recs if r.get("mode") == "blocking"]
            if blocking:
                atomic_write_json(d / "inbox" / f"answer-{blocking[0]['qid']}.json",
                                  {"qid": blocking[0]["qid"], "text": "hmm, tell me more",
                                   "source": "web", "intermediate": True})
                return
            time.sleep(0.02)

    t = threading.Thread(target=driver)
    t.start()
    scripted([
        {"say": "q", "kind": "ask_user", "question": "Proceed?", "mode": "blocking"},
        finish(status="partial", summary="ended mid-dialog"),
    ])
    status, _run_dir = run_routine(d, server_for(d), run_ts=TS)
    t.join()
    assert status == "partial"
    recs = [read_json(p) for p in (d / "questions" / "pending").glob("*.json")]
    assert len(recs) == 1 and recs[0]["mode"] == "deferred"   # open for the next run


@pytest.mark.flaky(reruns=2)   # a real driver thread races the ask window; starves under xdist load
def test_ambiguous_approval_reply_is_held_not_consumed(make_routine, scripted):
    """A reply that names neither option does not settle a blocking approval: it is held as a
    delayed user message, delivered after the decision, and the question stays open until a clear
    answer arrives (D38)."""
    d = make_routine(slug="heldreply", budgets={"ask_timeout_min": 1})
    import yaml as _yaml
    cfg = _yaml.safe_load((d / "routine.yaml").read_text())
    cfg["capabilities"] = {"actions": ["write_util"], "confirm": "always"}
    (d / "routine.yaml").write_text(_yaml.safe_dump(cfg))

    def driver():
        """Answer twice: first something that names neither option, then a clear decline."""
        deadline = time.time() + 180
        sent = 0
        while time.time() < deadline and sent < 2:
            recs = [read_json(p) for p in (d / "questions" / "pending").glob("*.json")]
            blocking = [r for r in recs if r.get("mode") == "blocking"]
            if blocking and not (d / "inbox" / f"answer-{blocking[0]['qid']}.json").exists():
                text = "Bin hier" if sent == 0 else "no thanks"
                atomic_write_json(d / "inbox" / f"answer-{blocking[0]['qid']}.json",
                                  {"qid": blocking[0]["qid"], "text": text, "source": "web"})
                sent += 1
            time.sleep(0.02)

    t = threading.Thread(target=driver)
    t.start()
    scripted([
        {"say": "new util", "kind": "write_util", "name": "frob",
         "content": '"""frob — test util.\n\nusage: gu frob\ntags: test, demo\nnet: none\nfs: roots\n"""\n'},
        finish(),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    t.join()
    assert status == "ok"
    events = transcript_events(run_dir)
    answers = [e["payload"] for e in events if e["type"] == "answer"]
    assert answers[0]["text"] == "Bin hier" and answers[0]["held"] is True
    assert answers[1]["text"] == "no thanks" and "held" not in answers[1]
    wu = next(e for e in events if e["type"] == "observation"
              and e["payload"]["kind"] == "write_util")
    assert wu["payload"]["declined"] and wu["payload"]["answer"] == "no thanks"
    # the held text reached the run as a NORMAL delayed message, after the decision
    assert any("Bin hier" in p.read_text(encoding="utf-8")
               for p in (run_dir / "consumed").glob("msg-*.json"))
    assert not list((d / "questions" / "pending").glob("*.json"))   # decline resolved it


def test_deferred_answer_reaches_the_live_run(make_routine, scripted):
    """An answer to a question this run filed as deferred is injected at the next turn boundary, so
    the run does not finish claiming the question is still open."""
    d = make_routine(slug="liveanswer")
    scripted([
        {"say": "q", "kind": "ask_user", "question": "Which color?", "mode": "deferred"},
        # the user answers on the Decisions page while the run is still going — the web
        # layer's exact answer-file shape, landing in the routine's own inbox
        {"say": "answer arrives", "kind": "write_file",
         "path": f"inbox/answer-q-{TS}-1.json",
         "content": {"qid": f"q-{TS}-1", "text": "blue", "source": "web",
                     "ts": "2026-07-08T07:01:00+00:00"}},
        {"say": "next turn", "kind": "read_file", "path": "main.md"},
        finish(),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    events = transcript_events(run_dir)
    inj = [e["payload"]["text"] for e in events if e["type"] == "user_injection"]
    assert any("Which color?" in t and "blue" in t for t in inj), inj
    assert not list((d / "questions" / "pending").glob("*.json"))   # record consumed
    assert not list((d / "inbox").glob("answer-*.json"))            # answer consumed
