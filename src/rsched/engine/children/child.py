"""The CHILD RUN — one concept, several scheduling modes — and how each mode is named.

An isolated run with its own directory, budget and recipe, and a declared relationship to its
parent; a mode says only WHEN it runs relative to that parent and WHO drives it. Every mode
obeys one contract: it never writes into its parent's directory; its budget is a slice of the
parent's remainder, not netted against its siblings'; and it HANDS BACK a summary, plus
whatever it wrote into its own `artifacts/` (`rsched/runs/handback.py`).
"""

from __future__ import annotations

PARALLEL = "parallel"        # the default: runs concurrently; the parent keeps working
SEQUENTIAL = "sequential"    # an ordered step: the parent waits for it before moving on
BRANCH = "branch"            # a conversation forked at a message; the USER drives it
# The escalation ladder: authority INVERTED — started by the ENGINE, its directive binds the run
# below it. The same contract, so a mode rather than a new kind of child.
OVERSIGHT = "oversight"

#: How each mode reads in prose the model sees — and, by its keys, the mode vocabulary itself.
MODE_NOUN = {
    PARALLEL: "parallel child run",
    SEQUENTIAL: "sequential child run",
    BRANCH: "branched child conversation",
    OVERSIGHT: "oversight run supervising the run below it",
}

#: The lower-case form the CLI transcript renders in its one-line rows.
MODE_SHORT = {PARALLEL: "child", SEQUENTIAL: "child (seq)", BRANCH: "branch",
              OVERSIGHT: "oversight"}

#: A `children` row's state for a child an EARLIER LEG started (`orphans.py`) — its own word,
#: never a live child's status.
ORPHANED = "orphaned-by-resume"


def mode_noun(mode: str) -> str:
    """How this mode is named to the model. An unknown mode reads as a plain child run rather
    than leaking a raw enum value into the prompt.
    """
    return MODE_NOUN.get(mode, "child run")


def mode_short(mode: str) -> str:
    """The mode as one lower-case word, for the CLI transcript's one-line rows."""
    return MODE_SHORT.get(mode, "child")


def finished_headline(*, mode: str, n: int, label: str, status: str, turns: int,
                      workflow: str = "") -> str:
    """THE headline for a child's exit. The turn boundary and a `wait` race to announce one, so
    the sentence exists only here. `workflow` is left out when unknown (a wait carries none).
    """
    what = f"pattern {workflow}, " if workflow else ""
    return (f"CHILD RUN FINISHED ({mode_noun(mode)}) — #{n} {label!r} "
            f"({what}status {status}, {turns} turns)")
