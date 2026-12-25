"""Self-audit's open decision rows as question items — the decisions that live in another
routine's LEDGER rather than as question records.

The rows are read from the item stream, the source the Messages page lists them from, so a card
is never built from a half-written report. A row is asked while its status is undecided and it
offers a real choice, and it reads as ANSWERED from what the operator's click wrote: the message
in self-audit's inbox and the durable marker that outlives it.
"""

from __future__ import annotations

from pathlib import Path

from rsched.config import ServerConfig
from rsched.core import memo, stamps
from rsched.core.paths import read_json
from rsched.hooks.store import hooks_path
from rsched.items.records import SELF_AUDIT_SLUG, read_report
from rsched.messages import audit_feedback, proofs

#: The status of a decision whose work is under way.
_IN_PROGRESS = "in_progress"
#: Statuses that mean the decision is already MADE, so there is nothing left to choose: every
#: disposal word of `docs/items.md`'s vocabulary, and the ones for work already started. A word
#: missing here re-asks every decision disposed of with it.
_DECIDED_STATUSES = frozenset({"settled", "closed", "done", _IN_PROGRESS, "in progress",
                               "authorized", "shipped", "building", "addressed", "dropped"})
#: How a detail opens when self-audit records a decision as made in prose, whatever its status.
_SETTLED_PREFIX = "SETTLED"


def audit_decisions(server: ServerConfig) -> list[dict]:
    """The ledger's open decisions, reused while the item stream, the durable answered-markers
    and the inbox (the queued answers) are unchanged.
    """
    rdir = server.routines_home / SELF_AUDIT_SLUG
    return memo.memoized(f"decisions:audit:{rdir}",
                         [hooks_path(server.routines_home), _markers_path(rdir), rdir / "inbox"],
                         lambda: _read_decisions(rdir))


def _markers_path(rdir: Path) -> Path:
    return rdir / "audit" / "decisions-answered.json"


def _valid_proof(decision: dict, options: list[str]) -> dict:
    """The decision's per-option proof map, or {} when it carries none the engine can read.

    Validated rather than trusted: the ledger is another routine's file, and a malformed map
    would hold the row in the Unproven band on a state no predicate could ever clear. A row
    without a proof is served without one; none is ever invented for it.
    """
    spec = decision.get("proof")
    if not isinstance(spec, dict) or not spec or proofs.problems(spec, options):
        return {}
    return {str(option): dict(entry) for option, entry in spec.items()}


def _asks(decision: dict, status: str, options: list[str], proof: dict) -> bool:
    """Whether the ledger row still puts a choice to the operator.

    EXACTLY ONE option is an acknowledgement, not a choice; none at all is a free-text ask and
    stays. A row already being built is hidden unless it carries a proof: only then can the page
    check the claim instead of trusting it, and keep the row until some option proves true.
    """
    if status in _DECIDED_STATUSES and not (proof and status == _IN_PROGRESS):
        return False
    detail = str(decision.get("detail") or "").lstrip().upper()
    return not detail.startswith(_SETTLED_PREFIX) and len(options) != 1


def _read_decisions(rdir: Path) -> list[dict]:
    """Self-audit's open decisions as meta-badged question items, the answered ones kept as
    receipts.

    A decision is answered while its answer is still QUEUED, whatever the report's age: no run
    has read it, so a report written since cannot be re-asking. Once consumed, the durable
    marker holds it answered until a NEWER report lists it open again.
    """
    report = read_report(rdir.parent)
    generated = str(report.get("generated") or "")
    queued = audit_feedback.queued_answer_words(rdir)
    markers = read_json(_markers_path(rdir))
    if not isinstance(markers, dict):
        markers = {}
    out = []
    for decision in report.get("decisions") or []:
        did = str(decision.get("id") or "").strip()
        options = [str(o) for o in (decision.get("options") or [])]
        proof = _valid_proof(decision, options)
        status = str(decision.get("status") or "").strip().lower()
        if not did or not _asks(decision, status, options, proof):
            continue
        text = str(decision.get("title") or did)
        if decision.get("detail"):
            text += "\n\n" + str(decision["detail"])
        row = {"qid": f"audit:{did}", "routine": SELF_AUDIT_SLUG, "mode": "deferred",
               "meta": True, "question": text, "options": options, "asked": generated}
        if proof:
            row["proof"] = proof
        marker = str(markers.get(did) or "")
        waiting = did.upper() in queued
        # The ledger's own record of the operator's answer. A row being built under a proof is
        # answered by it: its marker is older than the report that recorded it, so the marker
        # test alone would read the row as re-asked.
        resolution = str(decision.get("resolution") or "").strip()
        if (waiting or stamps.at_or_after(marker, generated)
                or (proof and status == _IN_PROGRESS and resolution)):
            row |= {"answered": True,
                    # his own words, then the ledger's record of them, then when he answered
                    "answer": queued.get(did.upper()) or resolution or f"answered {marker}",
                    "answer_source": "web",
                    # settled = a run has taken it: the message is gone from the inbox
                    "settled": not waiting}
        out.append(row)
    return out
