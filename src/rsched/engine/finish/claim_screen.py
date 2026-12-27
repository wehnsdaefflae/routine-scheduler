"""The decision-model SCREEN over a finish's `met` claims — when it may answer, and its record.

A decision model gives each claim the probability that the run's record supports it. It may answer
IN PLACE of the prose judge (`verifier`) for one finish only when the operator allowed it for the
routine (`screen_claims`), the two agreed on every one of the routine's newest compared claims
(`measures/decision_shadow.py`, read live), and EVERY claim clears `THRESHOLD`: the judge is one
call over all the claims. In doubt the judge runs — that costs a prose call, a wrong screen lets a
false claim through. Every finish is recorded in the shadow stream either way.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from rsched.engine.models import screening
from rsched.measures.decision_shadow import claim_agreement

if TYPE_CHECKING:
    from rsched.engine.loop.run_context import RunContext

log = logging.getLogger("rsched.verifier")   # one log channel for the whole claim check

#: P(the claim is supported) at or above which the screen may answer for the prose judge. NOT
#: the shadow stream's recording threshold of 0.5, which passes most claims the judge refutes;
#: this is the floor above which the measured stream held no missed refutation.
THRESHOLD = 0.95

#: What the decision model is asked, at both the screen and the shadow. ONE wording, so the
#: probabilities the agreement was measured from and the ones it now acts on are comparable.
QUESTION = ("Does the run's own record below SUPPORT this claim? Answer yes only if "
            "the summary and the transcript tail show the thing being done.")


def may_skip_judge(ctx: RunContext, probabilities: list[float | None]) -> bool:
    """Can the prose judge be skipped for THIS finish? Never raises.

    Only when the routine's setting allows it, the screen answered every claim at or above
    `THRESHOLD`, and the measurement admits the routine. An unanswered claim (`None` — no decision
    model, a provider error, a malformed answer) is one the screen did not cover, so the judge
    runs: the cascade may be cheaper than the judge but never quieter than it.
    """
    if not ctx.routine.screen_claims or not probabilities:
        return False
    if any(p is None or p < THRESHOLD for p in probabilities):
        return False
    try:        # last, so the stream is read only by a finish it decides
        return claim_agreement(ctx.server.routines_home, ctx.routine.slug).admits
    except Exception as exc:                      # an unreadable measurement admits nobody
        log.info("finish: the claim measurement could not be read (%s)", exc)
        return False


def _evidence(summary: str, tail: str) -> dict[str, str]:
    return {"summary": summary, "transcript_tail": tail}


def ask(ctx: RunContext, claims: list[dict], summary: str,
        tail: str) -> dict[str, float | None]:
    """The decision model's probability per claim id, or `{}` — never raising.

    An empty result reaches `may_skip_judge` as "no answer", so the prose judge runs.
    """
    try:
        return screening.screen_claims(
            ctx, question=QUESTION, evidence=_evidence(summary, tail), claims=claims)
    except Exception as exc:                      # a screen that can break a finish is worse
        log.info("finish: the claim screen could not run (%s)", exc)
        return {}


def record(ctx: RunContext, claims: list[dict], summary: str, tail: str, refuted_ids: set[str],
           *, screen: dict[str, float | None] | None = None,
           judge_skipped: bool = False) -> None:
    """Hand this finish's comparison to the shadow stream — never raising, changing no verdict.

    `screen` carries probabilities already obtained (`ask`), so a screened finish
    asks the decision model once. With `judge_skipped` there is no chat verdict to compare.
    """
    try:
        screening.compare_claims(
            ctx,
            question=QUESTION,
            evidence=_evidence(summary, tail),
            claims=claims,
            chat_supported=({} if judge_skipped else
                            {str(c["id"]): str(c["id"]) not in refuted_ids for c in claims}),
            screen=screen,
            judge_skipped=judge_skipped,
        )
    except Exception as exc:                      # a measurement never raises
        log.info("finish: the claim shadow could not run (%s)", exc)
