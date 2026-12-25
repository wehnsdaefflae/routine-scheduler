"""The decision-model SCREEN over a finish's `met` claims — who it may answer for, and its record.

A decision model gives each claim the probability that the run's record supports it. For a
routine in `MEASURED` it may answer IN PLACE of the prose judge (`verifier`) for one finish, and
only when EVERY claim clears `THRESHOLD`: the judge is one call over all the claims. A routine
not in the table keeps the judge — an unscreened routine costs a prose call, a wrongly screened
one lets a false claim through. Every finish is recorded in the shadow stream either way.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from rsched.engine.models import decision_shadow

if TYPE_CHECKING:
    from rsched.engine.loop.run_context import RunContext

log = logging.getLogger("rsched.verifier")   # one log channel for the whole claim check

#: P(the claim is supported) at or above which the screen may answer for the prose judge. NOT
#: the shadow stream's recording threshold of 0.5, which passes most claims the judge refutes;
#: this is the floor above which the measured stream held no missed refutation.
THRESHOLD = 0.95

#: The fewest agreeing pairs a routine needs before its agreement means anything: a routine at
#: 100% over three claims is not evidence. Set to admit exactly the operator's table.
MIN_PAIRS = 12

#: slug → (agreeing claims, claims compared) in the measurement window of
#: `.control/decision-shadow.jsonl`. The operator named these routines and no others; `screened`
#: still checks each entry's own figures, so one that stops saying 100% stops being screened.
MEASURED: dict[str, tuple[int, int]] = {
    "folder-reorg": (26, 26),
    "rules-review": (26, 26),
    "feeld-webui-maintainer": (21, 21),
    "moltbook-heartbeat": (20, 20),
    "config-optimizer": (13, 13),
    "fau": (12, 12),
}

#: What the decision model is asked, at both the screen and the shadow. ONE wording, so the
#: probabilities the table was measured from and the ones it now acts on are comparable.
QUESTION = ("Does the run's own record below SUPPORT this claim? Answer yes only if "
            "the summary and the transcript tail show the thing being done.")


def screened(slug: str) -> bool:
    """May this routine's finish claims be screened at all?

    True only for a routine the table names AND whose measurement is unanimous over at least
    `MIN_PAIRS` claims — the rule is what stops an edit adding a slug on three agreeing claims.
    """
    pairs = MEASURED.get(slug)
    if not pairs:
        return False
    agree, total = pairs
    return total >= MIN_PAIRS and agree == total


def may_skip_judge(slug: str, probabilities: list[float | None]) -> bool:
    """Can the prose judge be skipped for THIS finish?

    Only when the routine is screened, the screen answered for every claim, and every answer is
    at or above `THRESHOLD`. An unanswered claim (`None` — no decision model, a provider error,
    a malformed answer) is one the screen did not cover, so the judge runs: the cascade may be
    cheaper than the judge but never quieter than it.
    """
    if not probabilities or not screened(slug):
        return False
    return all(p is not None and p >= THRESHOLD for p in probabilities)


def _evidence(summary: str, tail: str) -> dict[str, str]:
    return {"summary": summary, "transcript_tail": tail}


def ask(ctx: RunContext, claims: list[dict], summary: str,
        tail: str) -> dict[str, float | None]:
    """The decision model's probability per claim id, or `{}` — never raising.

    An empty result reaches `may_skip_judge` as "no answer", so the prose judge runs.
    """
    try:
        return decision_shadow.screen_claims(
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
        decision_shadow.compare_claims(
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
