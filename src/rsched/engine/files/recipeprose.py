"""The RECIPE PROSE GATE — a recipe may not name a tool, refused where it is written.

The operator's standing order (*"we should have a standing order FOR MONTHS saying that
recipes don't mention utils by name"*) has been in the rule library and in `lint/toolnames.py` for
weeks, and it was still breached by 7 files across 5 routines when this routine measured it
with that same check over the whole live fleet (202 recipe files clean):
the order was written everywhere and ENFORCED nowhere. `rsched validate` reports a breach to
whoever runs the command, and `lint/documents.py` fails a LIBRARY write — but a routine's own
`main.md` and `stages/*.md` are written by a revise leg, by routine-improver and by the
routine itself, and none of those paths ever read the finished document back. So the breach
lands, nobody is told, and the only thing that would have caught it is a periodic
re-measurement by hand.

His decision closes that: the check belongs in the recipe-authoring PATH, at the moment the
write is made, which is also the one moment the writer can still fix it for free.

**What it refuses, and why that is not a token blocklist.** The check is `lint/toolnames.py`'s own
(`tool_names`), unchanged and shared, and it matches the CALL FORM — `gu <name>`,
`util name=<name>` — never a bare word. That distinction is the whole design: the rule says
*"the test is whether the line reads as* call this", so a document whose SUBJECT is a
component names it legitimately (a review of it, a verdict about it, a record of how a past
finding was produced), and a check keyed on the token alone would report the subject case as
a defect every time it ran. The catalog's meta-verbs are not tools either — prose telling a
run to look a capability up is the opposite of the breach.

**Why it refuses rather than warns.** A note in a validation report is what the last weeks
already were. The refusal arrives as the write's own error, on the turn that made it, naming
the capability wording to use instead — which is the only form of this order a writer can act
on without a second pass.

**What it does NOT gate.** Only `main.md` and `stages/*.md` under a routine dir: a recipe.
Not `tuning.yaml`, not a note, not an artifact, not this routine's own scripts — and not a
file whose breach was already there, because refusing an edit to an already-breaching recipe
would block the repair. A write that leaves the count where it found it is let through with
nothing said; only a write that INTRODUCES a breach is refused.
"""

from __future__ import annotations

from pathlib import Path

from rsched.library.stages import STAGES_DIR


def is_recipe(path: Path) -> bool:
    """Is this path a recipe document — `main.md`, or a `stages/*.md` beside one?

    Judged on the shape rather than on which routine owns it: every path that reaches the
    write gate is already resolved inside a routine dir the run may write, and the two
    spellings here are what `recipe_files` reads back.
    """
    if path.suffix.lower() != ".md":
        return False
    return path.name == "main.md" or path.parent.name == STAGES_DIR


def refusal(path: Path, before: str, after: str) -> str | None:
    """Why this recipe write must be refused, or None to let it through.

    `before`/`after` are the document's whole text either side of the change — a new file's
    `before` is empty. Only a NEW breach is refused: the findings are compared, so a write
    that repairs one, or leaves the same one standing while changing something else, is never
    blocked. Never raises: a defect in a linter must not be able to stop a run from writing.
    """
    if not is_recipe(path):
        return None
    try:
        from rsched.lint.toolnames import tool_names

        name = f"{STAGES_DIR}/{path.name}" if path.name != "main.md" else path.name
        was = {_subject(f) for f in tool_names(before, filename=name, subject="a recipe")}
        now = [f for f in tool_names(after, filename=name, subject="a recipe")
               if _subject(f) not in was]
    except Exception:                  # a lint defect may not block a write
        return None
    if not now:
        return None
    return ("REFUSED — this recipe would name a tool, which the operator's standing order "
            "forbids: an instruction names the CAPABILITY it needs, never the instrument. The "
            "file is UNCHANGED on disk. " + " ".join(now) + " Rewrite the step to say what it "
            "needs doing (a service or protocol name is fine) and let the run discover the "
            "tool from the live catalog, which is current by construction while a document "
            "naming one goes stale under it.")


def _subject(finding: str) -> str:
    """The tool a finding is about — what makes two findings the same breach.

    Compared rather than the whole sentence because the wording carries the filename, and an
    edit that only MOVES a pre-existing breach between stage files would otherwise read as a
    new one.
    """
    _, _, rest = finding.partition("names the tool `")
    tool, _, _ = rest.partition("`")
    return tool
