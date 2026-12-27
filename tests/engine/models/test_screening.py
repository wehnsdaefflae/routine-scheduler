"""A decision model's answer to one typed question, and the stream that keeps it beside the chat
model's: neither ever fails a run, and silence is never read as an answer."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ctx_builders import make_ctx
from helpers import server_config
from rsched.endpoints.decisions import Decision, DecisionAnswer
from rsched.engine.models import screening
from rsched.engine.models.screening import Screened


def _ctx(home: Path, *, models: dict | None = None):
    """A REAL RunContext over `home`, with a decision model configured unless `models` says
    otherwise."""
    return make_ctx(home, server=server_config(
        routines_home=home, decision_model="gemini-decision", decision_media_model="",
        decision_models=models if models is not None else {"gemini-decision": object()}))


def _rows(home: Path) -> list[dict]:
    p = home / ".control" / screening.SHADOW_FILE
    if not p.is_file():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line]


def _screen(ctx) -> Screened | None:
    return screening.screen(ctx, question="Is this a refusal?", evidence="some reply",
                            name="refusal", purpose="refusal · classify reply")


# ---- the question ----------------------------------------------------------------------------

def test_one_question_reaches_the_decision_model_and_records_nothing(tmp_path, monkeypatch):
    """The caller records, once it knows whether a chat model spoke as well."""
    asked = []

    def _decide(_ep, _ref, evidence, _images, questions, *, timeout, purpose):
        asked.append((evidence, [(q.name, q.type, q.question) for q in questions], purpose))
        return Decision(answers=[DecisionAnswer(name="refusal", type="yes_no",
                                                probabilities={"yes": 0.9}, probability=0.9)],
                        usage={"in": 10, "out": 2}, model="gemini-decision", provider="otari")

    monkeypatch.setattr(screening, "pick_decision_model", lambda *a, **k: ("ep", "ref"))
    monkeypatch.setattr(screening, "decide", _decide)
    assert _screen(_ctx(tmp_path)) == Screened(0.9, "gemini-decision", {"in": 10, "out": 2})
    assert asked == [("some reply", [("refusal", "yes_no", "Is this a refusal?")],
                      "refusal · classify reply")]
    assert _rows(tmp_path) == []


def test_no_decision_model_is_no_answer_and_no_call(tmp_path, monkeypatch):
    monkeypatch.setattr(screening, "_ask", lambda *a, **k: pytest.fail("a call was made"))
    assert _screen(_ctx(tmp_path, models={})) is None


def test_a_failed_call_is_no_answer_and_raises_nothing(tmp_path, monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError("provider said 400")

    monkeypatch.setattr(screening, "_ask", _boom)
    assert _screen(_ctx(tmp_path)) is None


# ---- the record ------------------------------------------------------------------------------

@pytest.mark.parametrize("chat_said", [True, False])
@pytest.mark.parametrize("probability", [0.97, 0.51, 0.03])
def test_the_row_records_both_answers(tmp_path, chat_said, probability):
    """The row carries the probability and the threshold it was read against, so a near coin-flip
    is visible AS one and a later reader can ask what another threshold would have decided."""
    screening.record(_ctx(tmp_path), Screened(probability, "gemini-decision", {"in": 10, "out": 2}),
                     site="refusal", chat_verdict=chat_said)
    [row] = _rows(tmp_path)
    assert row["chat_verdict"] is chat_said
    assert row["decision_verdict"] is (probability >= screening.THRESHOLD)
    assert row["agree"] is (row["decision_verdict"] is chat_said)
    assert row["probability"] == pytest.approx(probability)
    assert row["threshold"] == pytest.approx(screening.THRESHOLD)
    assert (row["site"], row["routine"], row["model"]) == ("refusal", "a-routine",
                                                           "gemini-decision")
    assert row["ts"] and row["run_id"] and row["usage"] == {"in": 10, "out": 2}
    assert row["judge_skipped"] is False and "error" not in row


def test_an_answer_with_no_probability_reads_as_unanswered(tmp_path, monkeypatch):
    """A malformed answer must not be read as `no`: an absent verdict and a negative verdict
    are different facts, and conflating them is how a measurement lies in the safe direction."""
    monkeypatch.setattr(screening, "_ask",
                        lambda *a, **k: Decision(answers=[], usage={"in": 1, "out": 0}))
    ctx = _ctx(tmp_path)
    screened = _screen(ctx)
    assert screened is not None and screened.probability is None
    screening.record(ctx, screened, site="refusal", chat_verdict=True)
    [row] = _rows(tmp_path)
    assert row["decision_verdict"] is None and row["agree"] is None
    assert "no probability" in row["error"]


def test_an_unwritable_control_dir_raises_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(screening, "append_jsonl",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("read-only fs")))
    screening.record(_ctx(tmp_path), Screened(0.9, "m", {}), site="refusal", chat_verdict=False)
    assert _rows(tmp_path) == []
