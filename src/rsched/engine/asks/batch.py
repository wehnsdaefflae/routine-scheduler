"""SEVERAL questions in ONE `ask_user` action.

Built ON the ask protocol: every record is filed by `protocol.handle_ask`, so a batch's cards are
single asks plus the `batch` id that says they were asked together. A batch never waits — parking
a run on the first of several answers is not something it could want, so `grammar` refuses
`mode: "blocking"` on one; a question that STOPPED the work says so in its record's class
(`askclass`).
"""

from __future__ import annotations

from rsched.core.ids import batch_id
from rsched.messages import askclass

from .grammar import PER_QUESTION
from .protocol import handle_ask


def _one(spec: dict) -> dict:
    """One entry of the batch as the single-question `ask_user` action it is filed as."""
    return {"kind": "ask_user", "mode": "deferred",
            "question": str(spec.get("question") or ""),
            **{f: spec[f] for f in PER_QUESTION if spec.get(f) is not None}}


def handle(loop, action: dict, poll_s: float) -> dict:
    """File one decision record per question, all sharing a batch id; never wait.

    The per-question observations are kept whole in `filed`, so the run sees which record each
    question became. A question refused before it filed costs the others nothing, and is named
    apart in `refused`: `count` and `blocking` are what REACHED the operator's page.
    """
    ctx = loop.ctx
    bid = batch_id(ctx.run_ts, ctx.turn)
    filed: list[dict] = []
    for spec in action.get("questions") or []:
        one = _one(spec if isinstance(spec, dict) else {})
        obs = handle_ask(loop, one, poll_s=poll_s, batch=bid)
        filed.append({**{k: v for k, v in obs.items() if k != "kind"},
                      "question": one["question"],
                      "class": askclass.of(request=obs.get("request"),
                                           blocks_work=one.get("blocks_work"))})
    refused = [{"question": f["question"], "error": f["error"]} for f in filed if f.get("error")]
    # once per distinct wording: the clause is about predicates, not about the question
    proof = "".join(dict.fromkeys(f["proof_note"] for f in filed if f.get("proof_note")))
    replaced = "".join(f["supersede_note"] for f in filed if f.get("supersede_note"))
    return {"kind": "ask_user", "batch": bid, "mode": "deferred",
            "count": sum(1 for f in filed if not f.get("error")), "filed": filed,
            **({"refused": refused, "refused_note": _refused_note(refused)} if refused else {}),
            **({"proof_note": proof} if proof else {}),
            **({"supersede_note": replaced} if replaced else {}),
            "blocking": sum(1 for f in filed
                            if f["class"] == askclass.BLOCKING and not f.get("error"))}


def _refused_note(refused: list[dict]) -> str:
    """What a refusal means for the run: nobody was asked, so re-file this turn."""
    return (f" {len(refused)} REFUSED, so {'it is' if len(refused) == 1 else 'they are'} "
            "on NO surface of his and nobody was asked — re-file this turn: "
            + "; ".join(r["error"] for r in refused))
