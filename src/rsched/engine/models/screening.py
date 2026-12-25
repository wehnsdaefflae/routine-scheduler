"""Typed questions put to a decision model, and the record of how its answers compare with a chat
model's.

Two sites ask: the refusal classifier (`refusal.py`) and the finish verifier (`finish/
verifier.py`). `screen` and `screen_claims` answer ahead of the chat model so it can be spared;
`compare` and `compare_claims` file both answers, so the bars those sites act at stay revisable.

Nothing here may fail a run or change a verdict it was handed. An absent answer is recorded as
absent, never as a no.
"""

from __future__ import annotations

import logging
from typing import Literal, NamedTuple

from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl
from rsched.endpoints.decisions import (
    Decision,
    DecisionQuestion,
    decide,
    default_decision_model,
    evidence_text,
    pick_decision_model,
)

log = logging.getLogger("rsched.engine.models.screening")

#: The instance-wide stream in `.control/`: agreement is a question over hundreds of calls, and a
#: run directory falls to retention.
SHADOW_FILE = "decision-shadow.jsonl"

#: Where a comparison comes from.
Site = Literal["refusal", "finish"]

#: P(yes) at or above which a recorded answer reads as a yes. The one threshold that is not a
#: tuning choice; every row names it, so a reader can rescore the stream with another.
THRESHOLD = 0.5

_TIMEOUT_S = 20

type Evidence = str | dict | list


class Screened(NamedTuple):
    """A decision model's answer to one typed question."""

    probability: float | None
    model: str
    usage: dict


def _available(ctx) -> bool:
    """Whether this routine has a decision model, resolved as the engine resolves one."""
    if not ctx.server.decision_models:
        return False
    try:
        return bool(default_decision_model(ctx.server, ctx.routine.models, images=False))
    except Exception:                             # a measurement never raises
        return False


def _ask_many(ctx, questions: list[DecisionQuestion], evidence: str, *,
              purpose: str = "shadow · verify claims") -> Decision:
    """Put several typed questions over one evidence to the routine's decision model. Raises on
    any transport failure; the callers do not.
    """
    endpoint, ref = pick_decision_model(ctx.server, None, images=False,
                                        roles=ctx.routine.models)
    return decide(endpoint, ref, evidence, [], questions, timeout=_TIMEOUT_S, purpose=purpose)


def _ask(ctx, question: str, evidence: str, *, name: str, purpose: str = "") -> Decision:
    """One typed question."""
    return _ask_many(ctx, [DecisionQuestion(name=name, type="yes_no", question=question)],
                     evidence, purpose=purpose or f"shadow · {name}")


def _screened(answered: Decision) -> Screened:
    probability = answered.answers[0].probability if answered.answers else None
    return Screened(probability, answered.model, answered.usage)


def screen(ctx, *, question: str, evidence: Evidence, name: str, purpose: str) -> Screened | None:
    """The decision model's answer to one question, or None when there is no such model or the call
    failed. Records nothing: `compare` does, once the caller knows whether a chat model spoke.
    """
    if not _available(ctx):
        return None
    try:
        return _screened(_ask(ctx, question, evidence_text(evidence), name=name,
                              purpose=purpose))
    except Exception as exc:                      # a measurement never raises
        log.info("decision screen at %s: %s", name, str(exc)[:300])
        return None


def compare(ctx, *, site: Site, question: str, evidence: Evidence, chat_verdict: bool | None,
            screened: Screened | None = None) -> bool | None:
    """Record the decision model's answer beside the chat model's, and return `chat_verdict`
    unchanged.

    `screened` is an answer the caller already has, recorded rather than asked for twice. With it,
    a `chat_verdict` of None means the screen's answer stood and no chat model was asked.
    """
    if screened is None and not _available(ctx):
        return chat_verdict
    skipped = screened is not None and chat_verdict is None
    error = ""
    if screened is None:
        try:
            screened = _screened(_ask(ctx, question, evidence_text(evidence), name=site))
        except Exception as exc:                  # a measurement never raises
            error = str(exc)[:300]
            log.info("decision shadow at %s: %s", site, error)
            screened = Screened(None, "", {})
    _record(ctx, site, chat_verdict, screened, judge_skipped=skipped,
            error=error or "the answer carried no probability")
    return chat_verdict


def _ask_claims(ctx, question: str, evidence: Evidence, claims: list[dict]) -> dict[str, Screened]:
    """Every claim's answer from ONE call, by claim id: many questions over one evidence is what
    a decision model is cheapest at. The call's usage rides the first claim only, so a fold over
    the claims reads its real cost.
    """
    asked = {f"c{i}": str(claim["id"]) for i, claim in enumerate(claims)}
    answered = _ask_many(
        ctx, [DecisionQuestion(name=name, type="yes_no",
                               question=f"{question}\n\nTHE CLAIM: {claim.get('text') or ''}")
              for name, claim in zip(asked, claims, strict=True)],
        evidence_text(evidence))
    probabilities = {a.name: a.probability for a in answered.answers}
    return {claim_id: Screened(probabilities.get(name), answered.model,
                               answered.usage if i == 0 else {})
            for i, (name, claim_id) in enumerate(asked.items())}


def screen_claims(ctx, *, question: str, evidence: Evidence,
                  claims: list[dict]) -> dict[str, float | None]:
    """The probability that the evidence supports each claim, by claim id: None for a claim the
    answer did not cover, `{}` when there is no decision model or the call failed. Records
    nothing.
    """
    claims = [c for c in claims if c.get("id")]
    if not claims or not _available(ctx):
        return {}
    try:
        answers = _ask_claims(ctx, question, evidence, claims)
    except Exception as exc:                      # a measurement never raises
        log.info("claim screen: %s", str(exc)[:300])
        return {}
    return {claim_id: answer.probability for claim_id, answer in answers.items()}


def compare_claims(ctx, *, question: str, evidence: Evidence,
                   claims: list[dict], chat_supported: dict[str, bool],
                   screen: dict[str, float | None] | None = None,
                   judge_skipped: bool = False) -> None:
    """Record one row per claim: the decision model's answer beside the prose judge's.

    `screen` is `screen_claims`' answer where the caller has one, recorded rather than asked for
    twice. `judge_skipped` says that answer stood in for the judge's, which the row must tell
    apart from a judge that said nothing.
    """
    claims = [c for c in claims if c.get("id")]
    if not claims or not _available(ctx):
        return
    answers: dict[str, Screened] = {}
    error = ""
    if screen is not None:
        answers = {claim_id: Screened(p, "", {}) for claim_id, p in screen.items()}
    else:
        try:
            answers = _ask_claims(ctx, question, evidence, claims)
        except Exception as exc:                  # a measurement never raises
            error = str(exc)[:300]
            log.info("decision shadow at finish: %s", error)
    for claim in claims:
        claim_id = str(claim["id"])
        _record(ctx, "finish", chat_supported.get(claim_id),
                answers.get(claim_id, Screened(None, "", {})), judge_skipped=judge_skipped,
                error=error or "the answer carried no probability for this claim",
                claim_id=claim_id, claims_in_call=len(claims))


def _record(ctx, site: Site, chat_verdict: bool | None, screened: Screened, *,
            judge_skipped: bool, error: str, **claim: str | int) -> None:
    """Append one comparison, or give up silently. `error` says why there is no probability, and is
    kept only when there is none; `agree` is then null, because an unanswered comparison is not a
    disagreement.
    """
    probability = screened.probability
    verdict = None if probability is None else probability >= THRESHOLD
    row = {
        "ts": now_iso(),
        "site": site,
        "routine": ctx.routine.slug,
        "run_id": ctx.run_id,
        **claim,
        "chat_verdict": chat_verdict,
        "decision_verdict": verdict,
        "agree": None if verdict is None or chat_verdict is None else verdict == chat_verdict,
        "probability": probability,
        "threshold": THRESHOLD,
        "model": screened.model,
        "usage": screened.usage,
        "judge_skipped": judge_skipped,
        **({"error": error} if verdict is None else {}),
    }
    try:
        append_jsonl(ctx.server.routines_home / ".control" / SHADOW_FILE, row)
    except Exception as exc:                      # a measurement never raises
        log.info("decision shadow: could not record the comparison (%s)", exc)
