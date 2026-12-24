"""ONE run's EXECUTION-CLAIM AUDIT, served for the panel beside its transcript.

The audit itself is `src/rsched/readmodels/claims/claim_audit.py`; this route only exposes it. Its
own module rather than another key on the run detail: `src/rsched/web/runs/api_runs.py` stands at
the house size bar, and a reader of the run page pays for the audit only when the panel asks for it
— the read parses the whole transcript, which the run index and the detail poll have no reason to
carry on every tick.

WHAT A READER OF THIS PAYLOAD MUST NOT CONCLUDE, restated here because this is the seam the
console reads and a renderer that forgets it undoes the instrument: `unsupported` is a statement
about THESE RECORDS, never a finding that an effect did not happen, and `uncovered` is the
honest limit rather than a row worth dropping. `coverage.statement` travels with every answer so
the surface can say so in the audit's own words, and `records` ({"prose": n, "invocations": n})
is what tells "nothing was claimed" apart from "nothing was read" — the panel
(`static/components/claimaudit.js`) renders the two differently and must be able to.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from rsched.readmodels.claims import claim_audit

from .api_runs import _run_dir

router = APIRouter(tags=["runs"])


@router.get("/runs/{run_id}/claims")
def run_claims(request: Request, run_id: str) -> dict:
    """The run's claims with their verdicts, its rejection chronology, the coverage limits and
    how much was read — `claim_audit.audit`'s payload unchanged, so one vocabulary serves the
    tests, the console and anything else that reads it.
    """
    _, run_dir = _run_dir(request, run_id)
    return claim_audit.audit(run_dir)
