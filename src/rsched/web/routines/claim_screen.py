"""What the claim screen's measurement says about one routine now, shown beside its setting
(`screen_claims`). The engine decides from the same reading at each finish.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from rsched.endpoints.decisions import default_decision_model
from rsched.measures.decision_shadow import MIN_PAIRS, WINDOW, claim_agreement

from .lookup import routine_info, server_of

router = APIRouter(tags=["claim-screen"])


@router.get("/routines/{slug}/claim-screen")
def claim_screen(request: Request, slug: str) -> dict:
    """`decision_model` is the model that would answer, "" when none can: no claim is then ever
    screened, whatever the pairs say.
    """
    cfg = routine_info(request, slug).cfg
    server = server_of(request)
    model = default_decision_model(server, cfg.models, images=False)
    measured = claim_agreement(server.routines_home, slug)
    return {"decision_model": model if model in server.decision_models else "",
            "readable": measured.readable,
            "agreed": measured.agreed, "compared": measured.compared,
            "needed": MIN_PAIRS, "window": WINDOW, "admits": measured.admits}
