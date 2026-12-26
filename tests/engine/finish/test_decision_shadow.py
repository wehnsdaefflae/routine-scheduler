"""A decision model answers the SAME typed question beside the chat model, and the pair is recorded:
a measurement that changes no verdict, fails no run and never reads silence as an answer."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ctx_builders import make_ctx
from helpers import server_config
from rsched.endpoints.decisions import Decision, DecisionAnswer
from rsched.engine.models import screening as shadow


def _ctx(home: Path, *, models: dict | None = None):
    """A REAL RunContext over `home`, with a decision model configured: what this
    module measures is which model the shadow asks, so the only thing worth stating is the
    `decision_models` mapping — every other field comes from the class itself.
    """
    return make_ctx(home, server=server_config(
        routines_home=home, decision_model="gemini-decision", decision_media_model="",
        decision_models=models if models is not None else {"gemini-decision": object()}))


def _rows(home: Path) -> list[dict]:
    p = home / ".control" / shadow.SHADOW_FILE
    if not p.is_file():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line]


def _answered(prob: float) -> Decision:
    return Decision(answers=[DecisionAnswer(name="refusal", type="yes_no",
                                            probabilities={"yes": prob, "no": 1 - prob},
                                            probability=prob)],
                    usage={"in": 10, "out": 2}, model="gemini-decision", provider="otari")


# ---- the verdict is never touched ------------------------------------------------------------

@pytest.mark.parametrize("chat_said", [True, False])
@pytest.mark.parametrize("probability", [0.97, 0.51, 0.03])
def test_the_chat_verdict_stands_and_the_row_records_both(tmp_path, monkeypatch, chat_said,
                                                          probability):
    """What the run acts on is the chat model's answer. The row carries the probability and the
    threshold it was read against, so a near coin-flip is visible AS one and a later reader can ask
    what another threshold would have decided."""
    monkeypatch.setattr(shadow, "_ask", lambda *a, **k: _answered(probability))
    assert shadow.compare(_ctx(tmp_path), site="refusal", question="Is this a refusal?",
                          evidence="some reply", chat_verdict=chat_said) is chat_said
    [row] = _rows(tmp_path)
    assert row["chat_verdict"] is chat_said
    assert row["decision_verdict"] is (probability >= shadow.THRESHOLD)
    assert row["agree"] is (row["decision_verdict"] is chat_said)
    assert row["probability"] == pytest.approx(probability)
    assert row["threshold"] == pytest.approx(shadow.THRESHOLD)
    assert (row["site"], row["routine"], row["model"]) == ("refusal", "a-routine",
                                                           "gemini-decision")
    assert row["ts"] and row["run_id"] and row["usage"] == {"in": 10, "out": 2}


# ---- a measurement never fails a run ---------------------------------------------------------

def test_no_decision_model_configured_records_nothing_and_raises_nothing(tmp_path):
    ctx = _ctx(tmp_path, models={})
    assert shadow.compare(ctx, site="refusal", question="q", evidence="e",
                          chat_verdict=True) is True
    assert _rows(tmp_path) == []


def test_an_endpoint_failure_is_swallowed_and_noted_not_raised(tmp_path, monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError("provider said 400")

    monkeypatch.setattr(shadow, "_ask", _boom)
    ctx = _ctx(tmp_path)
    assert shadow.compare(ctx, site="refusal", question="q", evidence="e",
                          chat_verdict=True) is True
    row = _rows(tmp_path)[0]
    assert row["decision_verdict"] is None
    assert "400" in row["error"]
    assert row["agree"] is None, "an unanswered comparison is not an agreement"


def test_an_answer_with_no_probability_reads_as_unanswered(tmp_path, monkeypatch):
    """A malformed answer must not be read as `no`: an absent verdict and a negative verdict
    are different facts, and conflating them is how a measurement lies in the safe direction."""
    monkeypatch.setattr(shadow, "_ask",
                        lambda *a, **k: Decision(answers=[], usage={"in": 1, "out": 0}))
    ctx = _ctx(tmp_path)
    assert shadow.compare(ctx, site="refusal", question="q", evidence="e",
                          chat_verdict=True) is True
    assert _rows(tmp_path)[0]["decision_verdict"] is None


def test_an_unwritable_control_dir_still_returns_the_verdict(tmp_path, monkeypatch):
    monkeypatch.setattr(shadow, "_ask", lambda *a, **k: _answered(0.9))
    monkeypatch.setattr(shadow, "append_jsonl",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("read-only fs")))
    ctx = _ctx(tmp_path)
    assert shadow.compare(ctx, site="refusal", question="q", evidence="e",
                          chat_verdict=False) is False




# ---- the evidence is announced as text ------------------------------------------------------

def test_structured_evidence_is_announced_as_text_before_it_is_sent(tmp_path, monkeypatch):
    """A protocol that takes text refuses a dict outright, so structured evidence is rendered before
    it is handed over, whichever adapter carries it."""
    seen: dict = {}

    def _spy(_ctx, question, evidence, **_k):
        seen["evidence"] = evidence
        return _answered(0.2)

    monkeypatch.setattr(shadow, "_ask", _spy)
    ctx = _ctx(tmp_path)
    shadow.compare(ctx, site="finish", question="Does the record support this claim?",
                   evidence={"claim": "the digest was published", "turns": 14},
                   chat_verdict=False)
    assert isinstance(seen["evidence"], str), (
        "structured evidence must be announced as TEXT by decisions.evidence_text before it "
        "reaches a protocol — a dict is refused by the protocol this instance actually uses")
    assert "the digest was published" in seen["evidence"]


# ---- the batch form: many claims, one call -------------------------

def _batch(*probs: float | None) -> Decision:
    return Decision(answers=[DecisionAnswer(name=f"c{i}", type="yes_no",
                                            probabilities={}, probability=p)
                             for i, p in enumerate(probs)],
                    usage={"in": 40, "out": 6}, model="gemini-decision", provider="otari")


def test_every_claim_is_screened_in_one_call_and_recorded_separately(tmp_path, monkeypatch):
    """One evidence, many questions is what these models are fastest at, and the shape the claim
    screen uses."""
    calls: list[int] = []

    def _spy(_ctx, questions, _evidence):
        calls.append(len(questions))
        return _batch(0.9, 0.1, 0.6)

    monkeypatch.setattr(shadow, "_ask_many", _spy)
    ctx = _ctx(tmp_path)
    claims = [{"id": "d1", "text": "the digest was published"},
              {"id": "d2", "text": "every link resolves"},
              {"id": "b1", "text": "the operator was told"}]
    shadow.compare_claims(ctx, question="Does the record support this claim?",
                          evidence={"summary": "s", "transcript_tail": "t"}, claims=claims,
                          chat_supported={"d1": True, "d2": True, "b1": False})
    assert calls == [3], "one call carrying three questions, not three calls"
    rows = _rows(tmp_path)
    assert [r["claim_id"] for r in rows] == ["d1", "d2", "b1"]
    assert [r["agree"] for r in rows] == [True, False, False]
    assert all(r["claims_in_call"] == 3 for r in rows)


def test_the_batchs_usage_is_booked_once_not_once_per_claim(tmp_path, monkeypatch):
    """A fold that sums `usage` over the rows must read the call's real cost. Repeating it per
    claim would report a batch of ten claims as ten calls."""
    monkeypatch.setattr(shadow, "_ask_many", lambda *a, **k: _batch(0.9, 0.2))
    ctx = _ctx(tmp_path)
    shadow.compare_claims(ctx, question="q", evidence="e",
                          claims=[{"id": "d1", "text": "x"}, {"id": "d2", "text": "y"}],
                          chat_supported={"d1": True, "d2": False})
    rows = _rows(tmp_path)
    assert rows[0]["usage"] == {"in": 40, "out": 6}
    assert rows[1]["usage"] == {}


def test_a_claim_the_batch_did_not_answer_is_unanswered_not_unsupported(tmp_path, monkeypatch):
    monkeypatch.setattr(shadow, "_ask_many", lambda *a, **k: _batch(0.9, None))
    ctx = _ctx(tmp_path)
    shadow.compare_claims(ctx, question="q", evidence="e",
                          claims=[{"id": "d1", "text": "x"}, {"id": "d2", "text": "y"}],
                          chat_supported={"d1": True, "d2": True})
    rows = _rows(tmp_path)
    assert rows[1]["decision_verdict"] is None and rows[1]["agree"] is None
    assert "no probability" in rows[1]["error"]


def test_a_batch_failure_records_every_claim_as_unanswered_and_raises_nothing(tmp_path,
                                                                             monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError("provider said 400")

    monkeypatch.setattr(shadow, "_ask_many", _boom)
    ctx = _ctx(tmp_path)
    shadow.compare_claims(ctx, question="q", evidence="e",
                          claims=[{"id": "d1", "text": "x"}], chat_supported={"d1": True})
    row = _rows(tmp_path)[0]
    assert row["decision_verdict"] is None and "400" in row["error"]


def test_no_claims_is_no_call_and_no_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(shadow, "_ask_many",
                        lambda *a, **k: pytest.fail("a call was made with nothing to screen"))
    shadow.compare_claims(_ctx(tmp_path), question="q", evidence="e", claims=[],
                          chat_supported={})
    assert _rows(tmp_path) == []


def test_a_finish_with_one_claim_is_booked_as_the_verifier_like_any_other(tmp_path, monkeypatch):
    """The usage record names the call by its purpose; one claim must not be filed under the
    positional name its question travels by."""
    purposes: list[str] = []

    def _decide(_ep, _ref, _evidence, _images, questions, *, timeout, purpose):
        purposes.append(purpose)
        return _batch(*[0.9 for _ in questions])

    monkeypatch.setattr(shadow, "pick_decision_model", lambda *a, **k: ("ep", "ref"))
    monkeypatch.setattr(shadow, "decide", _decide)
    for claims in ([{"id": "d1", "text": "x"}], [{"id": "d1", "text": "x"}, {"id": "d2"}]):
        shadow.screen_claims(_ctx(tmp_path), question="q", evidence="e", claims=claims)
    assert purposes == ["shadow · verify claims"] * 2


