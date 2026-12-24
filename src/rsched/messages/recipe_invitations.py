"""RECIPE REVISION INVITATIONS: a revision one routine proposed for another's recipe, waiting
for the routine that owns the recipe to run — the vocabulary of one `core.spool` family.

The proposer never edits the target's files: a revision is PROSE, and turning prose into an
edit takes a run that can read what the recipe is for. So an approved revision is handed to the
target, whose next run boots with its recipe unlocked for that leg and reads the invitation as
its instruction. Invitations are consumed only at a run's start, so a run already executing its
recipe is never rewritten underneath itself.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core import spool
from rsched.core.ids import now_iso
from rsched.core.paths import read_json

#: The spool family under `<routines_home>/.control/`, and the entry prefix (queue-ordered:
#: two routines may each propose a revision before the target next runs, and both are kept).
FAMILY = "recipe-revise"
PREFIX = "rr"
#: Past this many waiting invitations the proposer is refused rather than the queue growing
#: without bound.
MAX_PENDING = 8


def invite(routines_home: Path, target: str, *, lines: list[str], by: str, run_id: str,
           approved_by: str = "") -> Path | None:
    """File one invitation for `target`, or None when its queue is full. `approved_by` is the
    decision id the operator approved, kept per entry so who may rewrite whose recipe stays
    auditable.
    """
    if len(pending(routines_home, target)) >= MAX_PENDING:
        return None
    return spool.write(routines_home, FAMILY, target,
                       {"lines": list(lines), "by": by, "run_id": run_id,
                        "approved_by": approved_by, "filed_at": now_iso()},
                       prefix=PREFIX)


def pending(routines_home: Path, target: str) -> list[Path]:
    """`target`'s unconsumed invitations, in queue order."""
    return spool.pending(routines_home, FAMILY, target, PREFIX)


def take(routines_home: Path, target: str) -> list[dict]:
    """Consume every waiting invitation for `target` and return the records. One-shot: an entry
    is unlinked as it is read, and one that cannot be read or carries no line is dropped rather
    than retried forever.
    """
    out = []
    for path in pending(routines_home, target):
        rec = read_json(path)
        if isinstance(rec, dict) and [str(x) for x in (rec.get("lines") or []) if str(x).strip()]:
            out.append(rec)
        path.unlink(missing_ok=True)
    return out


def instruction(records: list[dict]) -> str:
    """What the target's leg is TOLD: whose words the lines are, what authorized them, and that
    it may refuse a line it finds wrong — it is the run that can see what the recipe is for.
    """
    body = "\n".join(f"- {line}" for rec in records
                     for line in (str(x).strip() for x in (rec.get("lines") or []))
                     if line)
    who = ", ".join(dict.fromkeys(str(rec.get("by") or "another routine") for rec in records))
    return (f"RECIPE REVISION handed to you by {who}, authorized by the operator (D198). THE "
            "LINES BELOW ARE NOT YOURS — they are what another routine concluded about your "
            "recipe from watching your runs. Your own recipe files (main.md / stages/ / "
            "tuning.yaml) are writable to you on THIS leg only.\n\n" + body + "\n\nMake the "
            "edits with edit_file (a narrow anchor, not a rewrite), read back what you wrote, "
            "and say in your summary what you changed and on whose line. You own this "
            "recipe: if a line is wrong about what your runs actually do, do NOT make that "
            "edit — say so in the summary with what you saw instead, and leave the file "
            "alone. `routine.yaml` is the operator's and stays sealed; a line that needs a "
            "config change goes out as a deferred ask_user carrying the patch.")
