"""The claim screen that may answer IN PLACE of the prose judge. A routine whose own setting allows
it, and whose measured agreement is unanimous over enough pairs, skips the judge when every claim
clears the threshold; every other finish reaches it, and the stream records which happened."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from ctx_builders import make_ctx
from helpers import server_config
from rsched.core.paths import append_jsonl
from rsched.endpoints.decisions import Decision, DecisionAnswer
from rsched.engine.finish import claim_screen, verifier
from rsched.engine.models import screening
from rsched.measures import decision_shadow

SLUG = "a-routine"
HIGH = claim_screen.THRESHOLD + 0.01


class _Completion:
    def __init__(self, parsed):
        self.parsed = parsed
        self.usage = {"in": 10, "out": 5}
        self.text = ""


def _pairs(home, agreed, disagreed=0, slug=SLUG):
    """Pairs as the stream's writer leaves them, the disagreements last."""
    append_jsonl(home / ".control" / decision_shadow.SHADOW_FILE, *(
        {"site": "finish", "routine": slug, "chat_verdict": agree, "decision_verdict": True,
         "agree": agree} for agree in [True] * agreed + [False] * disagreed))


def _loop(tmp_path, *, allowed=True, server=None):
    """A loop stub that COUNTS prose-judge calls — the thing the cascade is meant to avoid."""
    calls: list[dict] = []

    class _Endpoint:
        def complete(self, messages, **kw):
            calls.append({"messages": messages, **kw})
            return _Completion({"verdicts": []})

    # A REAL RunContext; only the registry is a double, because counting the judge's
    # calls is the whole measurement.
    ctx = make_ctx(tmp_path, slug=SLUG, routine_dir=tmp_path,
                   server=server or server_config(routines_home=tmp_path),
                   registry=SimpleNamespace(for_model=lambda kind, models, efforts: (
                       _Endpoint(), SimpleNamespace(model="m", effort="", temperature=0.0,
                                                    max_tokens=1000))))
    ctx.routine.screen_claims = allowed
    return SimpleNamespace(ctx=ctx, messages=[
        {"role": "assistant", "content": "I ran the checksum and it matched"}], calls=calls)


def _claims(*texts):
    return [{"id": f"d{i}", "text": t} for i, t in enumerate(texts, 1)]


def _screen(monkeypatch, probabilities):
    """Stub the typed screen and capture what the shadow was handed."""
    recorded: list[dict] = []
    monkeypatch.setattr(claim_screen, "ask", lambda *a, **k: dict(probabilities))
    monkeypatch.setattr(claim_screen, "record", lambda *a, **k: recorded.append(dict(k)))
    return recorded


# ---- who may be screened ---------------------------------------------------------------------

ENOUGH = decision_shadow.MIN_PAIRS


@pytest.mark.parametrize(("allowed", "agreed", "disagreed", "skipped"), [
    pytest.param(True, ENOUGH, 0, True, id="allowed-and-unanimous"),
    pytest.param(False, ENOUGH, 0, False, id="the-setting-is-off"),
    pytest.param(True, ENOUGH - 1, 0, False, id="too-few-pairs"),
    pytest.param(True, ENOUGH, 1, False, id="one-disagreement"),
    pytest.param(True, 0, 0, False, id="no-stream"),
])
def test_a_routine_is_screened_by_its_setting_and_its_own_measurement(
        tmp_path, monkeypatch, allowed, agreed, disagreed, skipped):
    _screen(monkeypatch, {"d1": HIGH})
    if agreed:
        _pairs(tmp_path, agreed, disagreed)
    loop = _loop(tmp_path, allowed=allowed)
    assert verifier.refuted(loop, _claims("a"), "summary") == []
    assert len(loop.calls) == (0 if skipped else 1)


def test_another_routines_pairs_admit_nobody_else(tmp_path, monkeypatch):
    _screen(monkeypatch, {"d1": HIGH})
    _pairs(tmp_path, ENOUGH, slug="another-routine")
    loop = _loop(tmp_path)
    verifier.refuted(loop, _claims("a"), "summary")
    assert len(loop.calls) == 1


def test_a_measurement_that_cannot_be_read_leaves_the_judge_in_place(tmp_path, monkeypatch):
    """Neither a stream that is no file nor a reader that raises may break a finish."""
    _screen(monkeypatch, {"d1": HIGH})
    (tmp_path / ".control" / decision_shadow.SHADOW_FILE).mkdir(parents=True)
    loop = _loop(tmp_path)
    assert verifier.refuted(loop, _claims("a"), "summary") == []

    def broken(*_a):
        raise RuntimeError("the reader broke")

    monkeypatch.setattr(claim_screen, "claim_agreement", broken)
    assert verifier.refuted(loop, _claims("a"), "summary") == []
    assert len(loop.calls) == 2


@pytest.mark.parametrize(("allowed", "probability", "reads"),
                         [(True, HIGH, 1), (False, HIGH, 0), (True, 0.5, 0)],
                         ids=["it-decides", "the-setting-is-off", "a-claim-is-below"])
def test_a_finish_reads_the_stream_at_most_once(tmp_path, monkeypatch, allowed, probability,
                                                reads):
    """And only when the measurement is what the answer still depends on."""
    _screen(monkeypatch, {"d1": probability, "d2": probability})
    seen = []
    monkeypatch.setattr(claim_screen, "claim_agreement", lambda home, slug: seen.append(slug)
                        or decision_shadow.ClaimAgreement(agreed=ENOUGH, compared=ENOUGH))
    verifier.refuted(_loop(tmp_path, allowed=allowed), _claims("a", "b"), "summary")
    assert seen == [SLUG] * reads


def test_the_threshold_is_the_measured_safe_floor():
    """The stream's own recording threshold passes most claims the judge refutes."""
    assert claim_screen.THRESHOLD >= 0.95 > screening.THRESHOLD


# ---- when the judge is skipped ---------------------------------------------------------------

@pytest.mark.parametrize(("probabilities", "skipped"), [
    pytest.param({"d1": HIGH, "d2": 0.99}, True, id="every-claim-clears"),
    pytest.param({"d1": HIGH, "d2": 0.4}, False, id="one-below"),
    pytest.param({"d1": HIGH, "d2": None}, False, id="one-unanswered"),
    pytest.param({}, False, id="no-answer-at-all"),
])
def test_the_judge_is_skipped_only_for_a_screened_finish_that_clears_whole(
        tmp_path, monkeypatch, probabilities, skipped):
    """The judge is ONE call over all the claims, so a partial skip saves nothing and loses its
    view of the rest; a screen that could not answer is never quieter than the judge."""
    recorded = _screen(monkeypatch, probabilities)
    _pairs(tmp_path, ENOUGH)
    loop = _loop(tmp_path)
    assert verifier.refuted(loop, _claims("a", "b"), "summary") == []
    assert len(loop.calls) == (0 if skipped else 1)
    [row] = recorded
    assert row["judge_skipped"] is skipped
    assert (row["screen"] or {}) == probabilities


# ---- what the stream keeps -------------------------------------------------------------------

@pytest.mark.parametrize(("allowed", "chat"), [(True, None), (False, True)],
                         ids=["judge-skipped", "judge-asked"])
def test_both_paths_reach_the_stream_from_one_question(tmp_path, monkeypatch, allowed, chat):
    """Through the REAL shadow. The agreement was measured from answers to one wording, so what it
    acts on has to answer the same. A skipped judge reads apart from one that said nothing, and
    adds no pair to the measurement: there is no verdict to compare."""
    asked: list[str] = []

    def decision(_ctx, questions, _evidence, **_kw):
        asked.extend(q.question for q in questions)
        return Decision(answers=[DecisionAnswer(name="c0", type="yes_no", probabilities={},
                                                probability=HIGH)],
                        usage={"in": 10, "out": 2}, model="gemini-decision", provider="otari")

    monkeypatch.setattr(screening, "_ask_many", decision)
    _pairs(tmp_path, ENOUGH)
    loop = _loop(tmp_path, allowed=allowed, server=server_config(
        routines_home=tmp_path, decision_model="gemini-decision", decision_media_model="",
        decision_models={"gemini-decision": object()}))
    verifier.refuted(loop, _claims("the page is live"), "summary")
    [question] = asked
    assert question.startswith(claim_screen.QUESTION) and "the page is live" in question
    row = [json.loads(line) for line in
           (tmp_path / ".control" / decision_shadow.SHADOW_FILE).read_text().splitlines()][-1]
    assert row["probability"] == HIGH
    assert (row["chat_verdict"], row["judge_skipped"]) == (chat, chat is None)
    assert decision_shadow.claim_agreement(tmp_path, SLUG).compared == ENOUGH + (chat is not None)
