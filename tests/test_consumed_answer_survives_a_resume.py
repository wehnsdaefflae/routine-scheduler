"""An answer the person wrote reaches EVERY leg of the run it answered, not only the one that
consumed its file. A deferred answer has one door into the prompt: boot consumes
`inbox/answer-<qid>.json`, records the `answer` event, and the digest it composes that leg
renders the words. A later leg recomposes that digest with the file already gone, and
`history.replay_messages` keeps `answer` events out of the prompt — so the words were in the
transcript and in no prompt, which a run cannot tell from an answer that never came: it acts on
the go-ahead alone and does the thing the answer told it not to do, in the person's name.
"""

from __future__ import annotations

from assist_builders import TS
from helpers import server_for
from rsched.core.paths import atomic_write_json
from rsched.endpoints.base import EndpointError
from rsched.engine.loop.runtime import run_routine
from scripted_endpoint import finish, util

#: What the person wrote: not a go-ahead but an INSTRUCTION, which is the case that costs
#: something when it is lost.
EDIT = "post it, but cut the second bullet and fix my name"
ASK = {"kind": "ask_user", "question": "Post the update?", "say": "Asking before I send."}


def _answer(d, qid: str, text: str = EDIT) -> None:
    atomic_write_json(d / "inbox" / f"answer-{qid}.json", {"qid": qid, "text": text})


def _qid(d) -> str:
    return next(p.stem for p in (d / "questions" / "pending").glob("*.json"))


def _down() -> EndpointError:
    """The leg ends here — what a crash or a restart leaves behind."""
    return EndpointError("provider down")


def _prompt(ep, call: int) -> str:
    return str(ep.calls[call]["messages"][0]["content"])


def test_a_resumed_leg_still_carries_the_answer_an_earlier_leg_consumed(make_routine, scripted):
    d = make_routine(slug="answered")
    server = server_for(d)

    # Leg 1 asks (deferred: the run continues) and then ends unauthored.
    ep = scripted([ASK, _down()])
    assert run_routine(d, server, run_ts=TS)[0] == "failed"
    qid = _qid(d)

    # He answers between the legs; leg 2 consumes the file and reads his words.
    _answer(d, qid)
    ep = scripted([util("nonexistent-util"), _down()])
    assert run_routine(d, server, run_ts=TS, resume_from=TS)[0] == "failed"
    assert EDIT in _prompt(ep, 0), "the leg that consumed the answer must read it"

    # Leg 3 has no file left to consume. His words must still be there.
    ep = scripted([finish()])
    assert run_routine(d, server, run_ts=TS, resume_from=TS)[0] == "ok"
    assert EDIT in _prompt(ep, 0), "a later leg lost the answer it was still acting on"


def test_one_answer_is_rendered_once_on_the_leg_that_consumed_it(make_routine, scripted):
    """The recovery must not double the fresh one: an answer said twice reads as two answers,
    and a reader cannot tell a repeat from a correction."""
    d = make_routine(slug="once")
    server = server_for(d)

    ep = scripted([ASK, _down()])
    assert run_routine(d, server, run_ts=TS)[0] == "failed"
    _answer(d, _qid(d))

    ep = scripted([finish()])
    assert run_routine(d, server, run_ts=TS, resume_from=TS)[0] == "ok"
    assert _prompt(ep, 0).count(EDIT) == 1


def test_only_a_boot_consumed_deferred_answer_is_recovered():
    """A BLOCKING answer's text is already inside its own `ask_user` observation and a mid-run
    one is already a `user_injection` — both replayed. Recovering those too would say them
    twice."""
    from rsched.engine.loop.history import consumed_answers

    events = [
        {"type": "answer", "payload": {"qid": "q-1", "question": "Q?", "text": EDIT,
                                       "source": "deferred"}},
        {"type": "answer", "payload": {"qid": "q-2", "text": "blocking", "source": "web"}},
        {"type": "answer", "payload": {"qid": "q-3", "text": "held", "source": "web",
                                       "held": True}},
        {"type": "answer", "payload": {"qid": "q-4", "question": "Q?", "text": "",
                                       "source": "deferred"}},
        {"type": "user_injection", "payload": {"text": "not an answer"}},
    ]
    assert consumed_answers(events) == [{"qid": "q-1", "question": "Q?", "answer": EDIT}]


def test_a_recovered_pair_claims_no_verdict_it_cannot_know():
    """The event carries the words and nothing else, so the patch receipt, the decline verdict
    and the proof line must all stay silent rather than assert a state nobody recorded."""
    from rsched.engine.loop.history import consumed_answers
    from rsched.messages import questions

    pair, = consumed_answers([{"type": "answer",
                               "payload": {"qid": "q-1", "question": "Q?", "text": EDIT,
                                           "source": "deferred"}}])
    assert questions.verdict_lines(pair) == ""
