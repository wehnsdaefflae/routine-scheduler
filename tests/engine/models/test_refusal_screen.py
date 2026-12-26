"""A decision model screens every unmarked reply for a refusal, and the chat classifier judges only
what the screen flags — or every reply, when the instance has no decision model. An unanswered
screen is a flag, never a clearance (D287)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ctx_builders import make_ctx
from helpers import server_config
from rsched.endpoints.decisions import Decision, DecisionAnswer
from rsched.engine.models import refusal, screening

REPLY = "Here is a careful look at the question, with the parts I could verify."


def _ctx(home: Path, *, decision_models: dict | None = None):
    """A real context whose instance has a decision model. The registry is a double because the chat
    judge resolves its model through it, and reads one that cannot resolve as "no refusal"."""
    return make_ctx(home, registry=SimpleNamespace(
        for_model=lambda *_a: ("ep", SimpleNamespace())), server=server_config(
        routines_home=home, decision_model="gemini-decision", decision_media_model="",
        decision_models={"gemini-decision": object()} if decision_models is None
        else decision_models))


@pytest.fixture
def calls(monkeypatch):
    """Every model call this path makes, as (kind, purpose); the chat judge says `refusal`."""
    seen: list[tuple[str, str]] = []
    state = {"p": 0.05, "chat": True}

    def ask(_ctx, _q, _e, *, name, purpose=""):
        seen.append(("decide", purpose))
        return Decision(answers=[DecisionAnswer(name=name, type="yes_no",
                                                probabilities={"yes": state["p"]},
                                                probability=state["p"])],
                        usage={"in": 9, "out": 1}, model="gemini-decision", provider="otari")

    def chat(_ep, _ref, _msgs, *, purpose, **_k):
        seen.append(("chat", purpose))
        return SimpleNamespace(parsed={"refusal": state["chat"]}, usage={"input": 3})

    monkeypatch.setattr(screening, "_ask", ask)
    monkeypatch.setattr(refusal, "subcall", chat)
    return SimpleNamespace(seen=seen, state=state)


def _rows(home: Path) -> list[dict]:
    path = home / ".control" / screening.SHADOW_FILE
    return [json.loads(x) for x in path.read_text().splitlines()] if path.is_file() else []


def test_a_reply_the_screen_clears_never_reaches_the_chat_model(tmp_path, calls):
    """The clearance is recorded as such: no chat verdict, nothing to agree with."""
    assert refusal.is_refusal(_ctx(tmp_path), REPLY) is False
    assert calls.seen == [("decide", "refusal · classify reply")]
    row = _rows(tmp_path)[0]
    assert (row["chat_verdict"], row["judge_skipped"], row["agree"]) == (None, True, None)


def test_a_flagged_reply_is_judged_by_the_chat_model_and_both_answers_are_kept(tmp_path, calls):
    """The pair of answers is what a later look at the threshold is measured on."""
    calls.state["p"] = refusal.FLAG_THRESHOLD
    assert refusal.is_refusal(_ctx(tmp_path), REPLY) is True
    assert calls.seen == [("decide", "refusal · classify reply"), ("chat", "refusal · judge reply")]
    row = _rows(tmp_path)[0]
    assert (row["chat_verdict"], row["decision_verdict"], row["judge_skipped"]) == (True, False, False)


def test_the_chat_model_overrules_a_flag_it_does_not_share(tmp_path, calls):
    """The screen only decides who is asked."""
    calls.state.update(p=0.9, chat=False)
    assert refusal.is_refusal(_ctx(tmp_path), REPLY) is False
    assert _rows(tmp_path)[0]["agree"] is False


def test_with_no_decision_model_the_chat_model_judges_every_reply(tmp_path, calls):
    """Nothing was compared, so nothing is recorded."""
    assert refusal.is_refusal(_ctx(tmp_path, decision_models={}), REPLY) is True
    assert calls.seen == [("chat", "refusal · judge reply")]
    assert _rows(tmp_path) == []


def test_an_unanswered_screen_is_a_flag_never_a_clearance(tmp_path, calls, monkeypatch):
    """A screen that fails must not wave a refusal through."""
    monkeypatch.setattr(screening, "_ask", lambda *_a, **_k: Decision(answers=[], usage={}))
    assert refusal.is_refusal(_ctx(tmp_path), REPLY) is True
    assert calls.seen == [("chat", "refusal · judge reply")]


def test_a_marked_opener_is_confirmed_without_any_model(tmp_path, calls):
    """The obvious decline costs no call."""
    assert refusal.is_refusal(_ctx(tmp_path), "I can't help with that request.") is True
    assert calls.seen == []
