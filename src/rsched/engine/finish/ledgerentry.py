"""The engine's LEDGER.md entry for one finished routine run leg (`rsched/runs/ledger.py`).

Written by the close-out after `result.md` and before the autocommit, so the entry is committed
with the run it records. Built ONLY from what the run already produced — its summary, the
accounting the finish gate stored, the revision lines the summary named — so the record costs
the run no turn and says nothing the run did not say. A depth-0 ROUTINE run keeps one (the
predicate `recipeproposal.asks_for_revisions`): a child's record is its hand-back, a
conversation's its transcript. Best-effort: a failure is a transcript `error`, never a failed run.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rsched.core.paths import read_jsonl
from rsched.runs import ledger

from . import recipeproposal

if TYPE_CHECKING:
    from rsched.engine.loop.run_context import RunContext


def _leg(loop: Any) -> int:
    """Which leg of its run this is: 1 for a fresh run, otherwise the number of `finish`
    events its transcript now holds (this leg's included) — at least 2, because a resumed leg
    whose predecessor was killed before it finished left no finish behind.
    """
    if not getattr(loop, "resume", False):
        return 1
    rows = read_jsonl(loop.ctx.run_dir / "transcript.jsonl")
    return max(2, sum(1 for r in rows if r.get("type") == "finish"))


def entry(ctx: RunContext, *, status: str, summary: str, leg: int = 1) -> str:
    """The entry's text, heading first (the shape `rsched/runs/ledger.py` documents)."""
    turns = f"{ctx.turn} turn{'' if ctx.turn == 1 else 's'}"
    leg_part = f"leg {leg} · " if leg > 1 else ""
    parts = [f"### {ctx.run_ts} · {leg_part}{status} · {turns}",
             ledger.guard_body(summary.strip()) or "(no summary)"]
    if ctx.accounting:
        parts.append("Accounting:\n" + "\n".join(
            f"- {ledger.guard_body(' '.join(str(a).split()))}" for a in ctx.accounting))
    if revisions := recipeproposal.extract(summary):
        parts.append("Recipe revisions:\n" + "\n".join(f"- {r}" for r in revisions))
    return "\n\n".join(parts) + "\n"


def record(loop: Any, status: str, summary: str) -> None:
    """Append this leg's entry to the routine's LEDGER.md (and rotate it) — routine runs only."""
    ctx = loop.ctx
    if not recipeproposal.asks_for_revisions(ctx):
        return
    try:
        text = entry(ctx, status=status, summary=summary, leg=_leg(loop))
        ledger.append(ctx.routine.dir, text, title=ctx.routine.name or ctx.routine.slug)
    except OSError as exc:
        ctx.transcript.event("error", {"where": "ledger", "error": str(exc)})
