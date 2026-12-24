"""The judge eval set on the console (D259 item 2): its cases, a person's label on each, and what
each judge model scored (`rsched/measures/judgeevals.py`). Operator-only — a case holds another
run's transcript text, so a routine token never reads it (`app.ROUTINE_TOKEN_DENIED_READS`).

A case is served WITHOUT its transcript tail and action record: the person labels from the
claim, the objection, the run's summary and what the run did next, and opens the run itself at
the deferral's turn when that is not enough. The full inputs stay where the scorer reads them.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from rsched.measures import judgeevals

router = APIRouter(tags=["judge-evals"])
SUMMARY_CHARS = 1200


class LabelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case: str
    label: str
    note: str = ""


@router.get("/judge-evals")
def judge_evals(request: Request) -> dict:
    """Every case, newest run first, each with its current label; the counts the panel heads
    with; and the newest score of each model.
    """
    home = request.app.state.server.routines_home
    labels = judgeevals.labels(home)
    cases = sorted(judgeevals.read_cases(home), key=lambda c: str(c.get("run_id")), reverse=True)
    rows = [{"id": c["id"], "run_id": c["run_id"], "turn": c.get("turn"), "claim": c["claim"],
             "objection": c.get("objection", ""),
             "summary": str(c.get("summary") or "")[:SUMMARY_CHARS], "after": c.get("after", {}),
             "label": (labels.get(c["id"]) or {}).get("label", "")} for c in cases]
    counts = {"cases": len(rows), **{k: sum(1 for r in rows if r["label"] == k)
                                     for k in judgeevals.LABELS}}
    scores: dict[str, dict] = {}
    for row in judgeevals.read_scores(home):
        scores[str(row.get("model"))] = row          # newest last, so newest wins
    return {"cases": rows, "counts": counts, "scores": list(scores.values()),
            "pass": {"agreement": judgeevals.PASS_AGREEMENT,
                     "min_labelled": judgeevals.MIN_LABELLED}}


@router.post("/judge-evals/label")
def label_case(request: Request, body: LabelBody) -> dict:
    """Record who was right in one case: `judge`, `run` or `unclear`. A later label replaces it."""
    try:
        return judgeevals.label(request.app.state.server.routines_home, body.case, body.label,
                                body.note)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
