"""A run asking a person: a deferred question, a blocking one answered, deferred or timed out, and
which free-text answers settle an approval."""



import threading
import time

import pytest

from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.asks.replies import is_approval, settles_approval
from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events
from scripted_endpoint import (
    finish,
)
from scripted_run import TS, run_scripted, scripted_server


@pytest.mark.parametrize(("answer", "approves", "settles"), [
    ("Approve", True, True),
    ("Do it. The mail is x@example.org", True, True),
    ("ja, mach das", True, True),
    ("Sure — go ahead", True, True),
    ("no, keep the old one", False, True),
    ("Decline.", False, True),
    ("decline", False, True),
    ("nein danke", False, True),
    ("Bin hier", False, False),                  # a presence ping
    ("what does this util do?", False, False),   # a question back
    ("", False, False),
])
def test_an_approval_is_settled_by_a_clear_yes_or_a_clear_no(answer, approves, settles):
    """Answers arrive as free text. A natural affirmative must not read as a decline, and
    anything that is neither leaves the question open and is held as a message."""
    assert (is_approval(answer), settles_approval(answer)) == (approves, settles)


def test_a_deferred_question_is_filed_and_the_run_goes_on(make_routine, scripted):
    d, ep, status, _run_dir, _events = run_scripted(make_routine, scripted, [
        {"say": "Need input eventually.", "kind": "ask_user", "question": "Which city?",
         "mode": "deferred"},
        finish(),
    ])
    assert status == "ok"
    qs = list((d / "questions" / "pending").glob("*.json"))
    assert len(qs) == 1 and read_json(qs[0])["question"] == "Which city?"
    assert "filed as deferred" in ep.calls[1]["messages"][-1]["content"]


def test_a_plain_questions_double_escaped_newlines_are_repaired(make_routine, scripted):
    """Some models double-escape newlines, which would reach the person as a literal backslash-n.
    Intake normalizes the question and default of plain questions only — approval/request text stays
    verbatim (it can embed util source where the two-character sequence is intended)."""
    d, _ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        {"say": "Ask.", "kind": "ask_user", "mode": "deferred",
         "question": "Two lines:\\nsecond", "default": "keep going\\nquietly"},
        finish(),
    ])
    assert status == "ok"
    q = read_json(next(iter((d / "questions" / "pending").glob("*.json"))))
    assert q["question"] == "Two lines:\nsecond"
    assert q["default"] == "keep going\nquietly"
    # the transcript event the chat renders carries the normalized text too
    ev = next(e for e in events if e["type"] == "question")
    assert ev["payload"]["question"] == "Two lines:\nsecond"


def test_a_blocking_question_waits_for_its_answer(make_routine, scripted):
    qid = f"q-{TS}-1"

    d = make_routine(slug="blocker")
    atomic_write_json(d / "inbox" / f"answer-{qid}.json",
                      {"qid": qid, "text": "yes, go", "source": "test"})
    ep = scripted([{"say": "Must know now.", "kind": "ask_user", "question": "Go?",
                    "mode": "blocking"}, finish()])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    assert [e["type"] for e in events].count("question") == 1
    ans = next(e for e in events if e["type"] == "answer")
    assert ans["payload"]["text"] == "yes, go"
    assert "user answered" in ep.calls[1]["messages"][-1]["content"]
    assert not list((d / "questions" / "pending").glob("*.json"))


def test_a_person_can_defer_a_blocking_question(make_routine, scripted):
    """The Decisions page's defer-to-next-run marker unblocks the wait WITHOUT deciding:
    the run continues on its stated default, the record stays open as deferred, and the
    marker is consumed (never mistaken for an answer later)."""
    qid = f"q-{TS}-1"
    d = make_routine(slug="deferrer")

    # The marker must land MID-WAIT, as the Decisions page writes it — a marker present at
    # boot is rightly swept as stale, since its run is over by definition. So wait for the
    # pending record (written when the question is asked, before the blocking wait) rather
    # than guessing a delay: a fixed timer races the run's boot and, whenever boot loses,
    # the marker is swept and the test fails on the 1m timeout path instead.
    def defer_once_asked():
        for _ in range(1500):
            if list((d / "questions" / "pending").glob("*.json")):
                atomic_write_json(d / "inbox" / f"answer-{qid}.json",
                                  {"qid": qid, "defer": True, "source": "web"})
                return
            time.sleep(0.02)

    timer = threading.Thread(target=defer_once_asked)
    timer.start()
    ep = scripted([{"say": "q", "kind": "ask_user", "question": "Replace the old copy?",
                    "mode": "blocking", "default": "keep the old copy"}, finish()])
    status, _run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    timer.join()
    assert status == "ok"
    obs = ep.calls[1]["messages"][-1]["content"]
    assert "DEFERRED this question" in obs
    assert "keep the old copy" in obs
    record = read_json(next((d / "questions" / "pending").glob("*.json")))
    assert record["mode"] == "deferred"          # open for the next run, no longer blocking
    assert not (d / "inbox" / f"answer-{qid}.json").exists()


def test_a_blocking_question_nobody_answers_is_deferred(make_routine, scripted):
    d, ep, status, _run_dir, _events = run_scripted(make_routine, scripted, [
        {"say": "q", "kind": "ask_user", "question": "Anyone?", "mode": "blocking"},
        finish(),
    ], slug="timeouter", budgets={"ask_timeout_min": 0})
    assert status == "ok"
    assert list((d / "questions" / "pending").glob("*.json"))
    assert "stays open as deferred" in ep.calls[1]["messages"][-1]["content"]
