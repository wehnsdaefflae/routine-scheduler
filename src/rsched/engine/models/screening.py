"""One typed question put to a decision model ahead of a chat model, and the record of how the two
answers compare.

`refusal.py` asks: `screen` answers before the chat model so it can be spared, and `record` files
both answers, so the threshold that site acts at stays revisable.

Nothing here may fail a run. An absent answer is recorded as absent, never as a no.
"""

from __future__ import annotations

import logging
from typing import NamedTuple

from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl
from rsched.endpoints.decisions import (
    Decision,
    DecisionQuestion,
    decide,
    default_decision_model,
    pick_decision_model,
)

log = logging.getLogger("rsched.engine.models.screening")

#: The instance-wide stream in `.control/`: agreement is a question over hundreds of calls, and a
#: run directory falls to retention.
SHADOW_FILE = "decision-shadow.jsonl"

#: P(yes) at or above which a recorded answer reads as a yes. The one threshold that is not a
#: tuning choice; every row names it, so a reader can rescore the stream with another.
THRESHOLD = 0.5

_TIMEOUT_S = 20


class Screened(NamedTuple):
    """A decision model's answer to one typed question; `probability` is None when it gave none."""

    probability: float | None
    model: str
    usage: dict


def _available(ctx) -> bool:
    """Whether this routine has a decision model, resolved as the engine resolves one."""
    if not ctx.server.decision_models:
        return False
    try:
        return bool(default_decision_model(ctx.server, ctx.routine.models, images=False))
    except Exception:                             # a screen never raises
        return False


def _ask(ctx, question: str, evidence: str, *, name: str, purpose: str) -> Decision:
    """Put one yes/no question to the routine's decision model. Raises on any transport failure;
    `screen` does not.
    """
    endpoint, ref = pick_decision_model(ctx.server, None, images=False,
                                        roles=ctx.routine.models)
    return decide(endpoint, ref, evidence, [],
                  [DecisionQuestion(name=name, type="yes_no", question=question)],
                  timeout=_TIMEOUT_S, purpose=purpose)


def screen(ctx, *, question: str, evidence: str, name: str, purpose: str) -> Screened | None:
    """The decision model's answer to one question, or None when there is no such model or the call
    failed. Records nothing: `record` does, once the caller knows whether a chat model spoke.
    """
    if not _available(ctx):
        return None
    try:
        answered = _ask(ctx, question, evidence, name=name, purpose=purpose)
        probability = answered.answers[0].probability if answered.answers else None
        return Screened(probability, answered.model, answered.usage)
    except Exception as exc:                      # a screen never raises
        log.info("decision screen at %s: %s", name, str(exc)[:300])
        return None


def record(ctx, screened: Screened, *, site: str, chat_verdict: bool | None) -> None:
    """Append one comparison to the stream, or give up silently.

    `chat_verdict` is None when the screen's answer stood and no chat model was asked. `agree` is
    null unless both answered, because an unanswered comparison is not a disagreement.
    """
    probability = screened.probability
    verdict = None if probability is None else probability >= THRESHOLD
    row = {
        "ts": now_iso(),
        "site": site,
        "routine": ctx.routine.slug,
        "run_id": ctx.run_id,
        "chat_verdict": chat_verdict,
        "decision_verdict": verdict,
        "agree": None if verdict is None or chat_verdict is None else verdict == chat_verdict,
        "probability": probability,
        "threshold": THRESHOLD,
        "model": screened.model,
        "usage": screened.usage,
        "judge_skipped": chat_verdict is None,
        **({"error": "the answer carried no probability"} if verdict is None else {}),
    }
    try:
        append_jsonl(ctx.server.routines_home / ".control" / SHADOW_FILE, row)
    except Exception as exc:                      # a record never raises
        log.info("decision shadow: could not record the comparison (%s)", exc)
