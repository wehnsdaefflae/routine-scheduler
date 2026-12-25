"""The CHILD RUN — one concept, several scheduling modes (F338).

The single definition the child machinery reads from, so the prompt copy, observations and docs
cannot drift into separate mental models. A child run is an isolated run with its own
directory, budget and recipe, and a declared relationship to its parent. A parallel and a
sequential `child` (its `mode` field, D241) and a conversation `branch` differ only in MODE —
when it runs relative to the parent and who drives it.

Every mode obeys one contract:

1. **Isolation.** A child gets its OWN directory and never writes into its parent's.
2. **A budget of its own**, sliced from the parent's remainder as it starts. Parallel siblings
   are not netted against each other (by choice); the run-level budget still ends the tree once
   their usage folds back.
3. **A HAND-BACK.** Summary always; FILES by writing into its own `artifacts/`, which the engine
   copies to the parent's `artifacts/from-<noun>-<key>/`, naming the landed paths
   (`rsched/runs/handback.py`). Nothing in the action schema, so a non-child run pays nothing.
"""

from __future__ import annotations

# The scheduling modes: when a child runs relative to its parent, and who drives it.
PARALLEL = "parallel"        # the default: runs concurrently; the parent keeps working
SEQUENTIAL = "sequential"    # an ordered step: the parent waits for it before moving on
BRANCH = "branch"            # a conversation forked at a message; the USER drives it
# The escalation ladder: authority INVERTED — started by the ENGINE, its directive binds the run
# below it. Same three-part contract, so a mode rather than a new kind of child.
OVERSIGHT = "oversight"

# How each mode reads in prose the model sees — and, by its keys, the mode vocabulary itself.
MODE_NOUN = {
    PARALLEL: "parallel child run",
    SEQUENTIAL: "sequential child run",
    BRANCH: "branched child conversation",
    OVERSIGHT: "oversight run supervising the run below it",
}

#: The lower-case form the CLI transcript renders in its one-line rows (D241).
MODE_SHORT = {PARALLEL: "child", SEQUENTIAL: "child (seq)", BRANCH: "branch",
              OVERSIGHT: "oversight"}


def mode_noun(mode: str) -> str:
    """How this mode is named to the model. An unknown mode reads as a plain child run rather
    than leaking a raw enum value into the prompt.
    """
    return MODE_NOUN.get(mode, "child run")


def finished_headline(*, mode: str, n: int, label: str, status: str, turns: int,
                      workflow: str = "") -> str:
    """THE headline for a child's exit — one wording, whichever reporter gets there first.

    Two paths race to announce an exit (`control.announce_finished_subruns` and a `wait` in
    `observations.children`); this is the only place the sentence exists, the mode named inside it
    (D246). `workflow` is left out when unknown (a wait does not carry it).
    """
    what = f"pattern {workflow}, " if workflow else ""
    return (f"CHILD RUN FINISHED ({mode_noun(mode)}) — #{n} {label!r} "
            f"({what}status {status}, {turns} turns)")


def mode_short(mode: str) -> str:
    """The mode as one lower-case word, for the CLI transcript's one-line rows."""
    return MODE_SHORT.get(mode, "child")
