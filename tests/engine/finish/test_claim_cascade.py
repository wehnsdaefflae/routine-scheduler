"""The claim screen that may answer IN PLACE of the prose judge. A routine the operator named, whose
measured agreement is unanimous over enough pairs, skips the judge when every claim clears the
threshold; every other finish reaches it, and the stream records which happened."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from ctx_builders import make_ctx
from helpers import server_config
from rsched.endpoints.decisions import Decision, DecisionAnswer
from rsched.engine.finish import claim_screen, verifier
from rsched.engine.models import screening

#: The six routines the operator named, and the three he named as keeping the judge.
SCREENED = {"folder-reorg", "rules-review", "feeld-webui-maintainer", "moltbook-heartbeat",
            "config-optimizer", "fau"}
KEPT = {"tv-show-tracker-seedbox-manager", "global-utils-review", "freelance-hunter"}
HIGH = claim_screen.THRESHOLD + 0.01


class _Completion:
    def __init__(self, parsed):
        self.parsed = parsed
        self.usage = {"in": 10, "out": 5}
        self.text = ""


def _loop(tmp_path, slug, parsed=None, **ctx):
    """A loop stub that COUNTS prose-judge calls — the thing the cascade is meant to avoid."""
    calls: list[dict] = []

    class _Endpoint:
        def complete(self, messages, **kw):
            calls.append({"messages": messages, **kw})
            return _Completion(parsed if parsed is not None else {"verdicts": []})

    # A REAL RunContext; only the registry is a double, because counting the judge's
    # calls is the whole measurement.
    ctx = make_ctx(tmp_path, slug=slug, routine_dir=tmp_path, **ctx,
                   registry=SimpleNamespace(for_model=lambda kind, models, efforts: (
                       _Endpoint(), SimpleNamespace(model="m", effort="", temperature=0.0,
                                                    max_tokens=1000))))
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

def test_exactly_the_routines_he_named_are_screened():
    """His answer is the authority on WHO; every other routine, those created since included, keeps
    the judge."""
    assert set(claim_screen.MEASURED) == SCREENED
    assert all(claim_screen.screened(slug) for slug in SCREENED)
    assert not any(claim_screen.screened(slug)
                   for slug in (*KEPT, "deficit-coach", "a-routine-created-tomorrow"))


@pytest.mark.parametrize(("agree", "total"), [(3, 3), (25, 26)],
                         ids=["too-few-pairs", "short-of-unanimous"])
def test_an_entry_is_checked_against_its_own_figures(monkeypatch, agree, total):
    """A listed routine whose figures stop saying 100% over enough claims stops being screened
    without anyone remembering to delete the line."""
    monkeypatch.setitem(claim_screen.MEASURED, "folder-reorg", (agree, total))
    assert not claim_screen.screened("folder-reorg")


def test_the_threshold_is_the_measured_safe_floor():
    """The judge refuted claims the screen scored up to 0.942; none from 0.95 up. The stream's own
    recording threshold passes most of them."""
    assert claim_screen.THRESHOLD >= 0.95 > screening.THRESHOLD


# ---- when the judge is skipped ---------------------------------------------------------------

@pytest.mark.parametrize(("slug", "probabilities", "skipped"), [
    pytest.param("folder-reorg", {"d1": HIGH, "d2": 0.99}, True, id="every-claim-clears"),
    pytest.param("folder-reorg", {"d1": HIGH, "d2": 0.4}, False, id="one-below"),
    pytest.param("folder-reorg", {"d1": HIGH, "d2": None}, False, id="one-unanswered"),
    pytest.param("folder-reorg", {}, False, id="no-answer-at-all"),
    pytest.param("global-utils-review", {"d1": 1.0, "d2": 1.0}, False, id="a-kept-routine"),
    pytest.param("deficit-coach", {"d1": 1.0, "d2": 1.0}, False, id="an-unnamed-routine"),
])
def test_the_judge_is_skipped_only_for_a_screened_finish_that_clears_whole(
        tmp_path, monkeypatch, slug, probabilities, skipped):
    """The judge is ONE call over all the claims, so a partial skip saves nothing and loses its
    view of the rest; a screen that could not answer is never quieter than the judge."""
    recorded = _screen(monkeypatch, probabilities)
    loop = _loop(tmp_path, slug)
    assert verifier.refuted(loop, _claims("a", "b"), "summary") == []
    assert len(loop.calls) == (0 if skipped else 1)
    [row] = recorded
    assert row["judge_skipped"] is skipped
    assert (row["screen"] or {}) == probabilities


# ---- what the stream keeps -------------------------------------------------------------------

@pytest.mark.parametrize(("slug", "chat"), [("folder-reorg", None), ("deficit-coach", True)],
                         ids=["judge-skipped", "judge-asked"])
def test_both_paths_reach_the_stream_from_one_question(tmp_path, monkeypatch, slug, chat):
    """Through the REAL shadow. The table was measured from answers to one wording, so what it acts
    on has to answer the same; and a skipped judge reads apart from one that said nothing."""
    asked: list[str] = []

    def decision(_ctx, questions, _evidence, **_kw):
        asked.extend(q.question for q in questions)
        return Decision(answers=[DecisionAnswer(name="c0", type="yes_no", probabilities={},
                                                probability=HIGH)],
                        usage={"in": 10, "out": 2}, model="gemini-decision", provider="otari")

    monkeypatch.setattr(screening, "_ask_many", decision)
    loop = _loop(tmp_path, slug, server=server_config(
        routines_home=tmp_path, decision_model="gemini-decision", decision_media_model="",
        decision_models={"gemini-decision": object()}))
    verifier.refuted(loop, _claims("the page is live"), "summary")
    [question] = asked
    assert question.startswith(claim_screen.QUESTION) and "the page is live" in question
    [row] = [json.loads(line) for line in
             (tmp_path / ".control" / screening.SHADOW_FILE).read_text().splitlines()]
    assert row["probability"] == HIGH
    assert (row["chat_verdict"], bool(row.get("judge_skipped"))) == (chat, chat is None)
