"""General task — the sane default workflow.

Orient, do the instruction's work in verified steps, keep the state the next run reads.

The recipe built from this pattern is the shortest prose that makes its control flow executable, 400
lines at most. A fact a run can look up (a path, an id, a decided question) belongs in state or
config, not in a paragraph every run reads again. A review that asks for a shorter recipe counts
apart what this pattern wrote and what the routine's own runs added.

This file is a PATTERN, not a program: the orchestrator never executes it, it acts it out in
engine actions, following the control flow below (its branches, loops and error handling).
Decomposition turns the pattern into the routine's own recipe (main.md + stages/).
"""

# --- Parameter contract -------------------------------------------------------------------------
# These imports do not resolve at run time. Each names one piece of information the clarifier must
# fix for THIS routine — its type and meaning live in the trailing comment.
from routine.params import (
    DELIVERABLE,    # str       — the concrete artifact this routine produces, and where it lives
    SOURCES,        # list[str] — the inputs/feeds each run draws from (may be empty)
    SINCE_MARKER,   # str       — how "new since the last run" is tracked (a file under state/)
)

# The engine actions this pattern uses, shown as ordinary calls for readability.
from routine.actions import (read_file, write_file, util, write_util, child, children,
                             wait, ask_user, finish)
from routine.state import phase    # the cross-run lifecycle phase (state/phase.json)

META = {
    "name": "General task",
    "slug": "general-task",
    "description": "The sane default — orient, do the work in verified steps, keep the state "
                   "the next run reads.",
    "when_to_use": "Most recurring instructions with no more specific pattern: collect / produce "
                   "/ maintain something on a schedule, tend a long-running goal, run a periodic "
                   "check. Use it when the instruction says WHAT to deliver and the HOW is "
                   "ordinary tool work.",
    "version": 35,
    "tags": ["general", "research", "tool-use"],
    "includes": ["ask-policy", "web-research", "decision-record"],
    "tools": None,          # None = every action kind is allowed
}

PHASES = ["bootstrap", "steady", "wrap-up"]     # the cross-run lifecycle, in state/phase.json

# What one finished run leaves behind: one line per outcome, naming the step that produces it.
DONE_WHEN = [
    "d1 · pick_work — everything due this run is taken on, or recorded with why it waits",
    "d2 · verify — every piece delivered was read back or checked and says what the check "
    "showed",
    "d3 · recheck — the sources were asked once more before finishing and what they showed is "
    "recorded",
]


class NeedsDecision(Exception):
    """A choice only the user can make — raised to file a deferred question and carry on."""


class ExternalBlocker(Exception):
    """This item can't proceed right now (a source is down, an answer is pending)."""


def main():
    """One run of the routine — the top-level control flow."""
    orient()                                    # consume the state digest before anything new

    if phase.current() == "wrap-up":
        return wrap_up()                        # terminal: the goal is reached — verify once, hand over, stop

    if phase.current() == "bootstrap":
        bootstrap()                             # first run(s): set up state/, then carry on
        # fall through — a bootstrap run still delivers a first real increment, so the routine
        # is useful after its FIRST fire rather than after its second.

    work = pick_work()                          # what THIS run delivers (finish in-progress work first)
    if not work:
        # ESTABLISH it, don't assume it: the sources were checked and came back empty. Say that
        # plainly and finish — an idle run reported honestly beats an invented increment.
        return finish("ok", "Nothing due this run; sources checked, standing obligations guarded.")

    if separable(work):
        # Separable bulk work → parallel children, each with a self-contained prompt + disjoint
        # outputs. Keep working, then fold in their results.
        for chunk in batches(work):
            child(chunk)
        collect_children()
    else:
        for item in work:
            try:
                verify(execute(item))           # do it, then read it back — never assume
            except NeedsDecision as decision:
                ask_user(decision, mode="deferred")   # → Decisions page; this item waits for the answer
            except ExternalBlocker:
                continue                        # can't proceed now; move to the next item

    recheck()                                   # more is often due once this pass lands — look before finishing
    own_tooling()                               # a helper this run wrote is indexed in the recipe, or the next run cannot find it
    update_state()                              # what a later run reads; phase only at a milestone
    return finish("ok", "what was delivered, decisions taken, open ends")


def orient():
    """Consume the state digest before exploring anything new, so no known dead end is retried.

    It carries the phase, the last result and the user's messages and answers: what the last run
    left. Never re-read the run's history to orient."""


def own_tooling():
    """A routine that has written helper scripts for itself INDEXES them in its own recipe.

    The index names, for each helper, how it is CALLED and what it does in one line, and the
    order the helpers run in where they form a sequence. A routine's own helper is not called
    the way a shared capability is, and neither call falls back to the other, so a helper called
    by the filename a directory listing shows resolves to nothing. Past a handful of helpers,
    index the directory and let each helper's own docstring carry its arguments: a copied
    argument list goes stale as the code moves. A call that comes back "missing" is a defect in
    this index, not something to retry: fix the reference in the run that hit it.

    The same holds for a shared capability whose call shape a run keeps getting wrong. When a
    run establishes the working form of a call, it writes that form into the STEP that makes the
    call, beside the instruction that needs it: a step is read because the run is in it, a note
    only when a run thinks to look. Name the CAPABILITY and the shape of the request, never a
    tool's whole flag list. A usage rejection is evidence the recipe is stale: confirm the
    current form from the tool itself and fix the step, so the next run inherits a call that
    works.

    A helper's ordinary output fits one observation. What the engine's cap cuts off spills to a file
    every run then pages, so the fix is in the helper, never a caution to the run: a budget per
    record, a mark where it clipped, a flag for the full text, and the index naming the budgeted
    call.

    A step says what its script demands. When a script judges the step's work, the step lists the
    criteria it refuses on; when the step reads or writes a path, the step names the path. Otherwise
    every run learns them by being refused.

    A prohibition is worth only the call it points at. When you forbid a way of getting at
    something, name the call that replaces it and check that it answers the question the runs were
    asking; their action records show whether they obeyed. An order is worth only the data some call
    puts in front of the run: "judge anything older than seven days" needs a call that reports the
    age. Make the call the step already names report it, reconcile there data stored in two shapes,
    and treat an absent value as unknown: only a recorded zero is evidence. A requirement's proof of
    compliance lands on a surface the run can write (the finish summary, a state file, a script's
    output); one whose surface is gone is retired."""


def bootstrap():
    """First run(s): set up state/ and the basic loop, then continue into this run's normal work.

    Create state/, understand the instruction's domain, and file deferred questions for genuinely
    pivotal unknowns (ask-policy). Advance state/phase.json to 'steady' once the basic loop can
    run. A first fire that delivers nothing but setup costs the user a whole cadence."""


def pick_work():
    """Decide what this run delivers, from the instruction, the phase and any user messages.

    Prefer finishing in-progress work; guard standing obligations first. Draw new items from
    SOURCES since SINCE_MARKER. Take everything that is genuinely due — this is a work LIST, not a
    token gesture.

    A recurring step whose last two or three results were the same is a finding about its form. Do
    it once more if it is due and, in the same run, put one decision to the principal with the
    readings, how often it repeated and a different approach to try; or park it with the date it
    went quiet."""


def recheck():
    """Before finishing, ask ONCE MORE whether more is due.

    The pass you just completed is the commonest thing that reveals it: a source paginated, a
    fixed item unblocked the next one, an answer arrived mid-run, a delivery exposed the gap
    behind it.

    Re-run pick_work. If it comes back with items and the remaining budget can still deliver AND
    verify them cleanly, do them now — then ask again.

    Stop when pick_work comes back empty, or at a clean boundary when the budget can no longer
    finish and verify the next item — never half-built."""


def separable(work):
    """True when the work splits into independent chunks whose own context or budget would crowd
    out the rest of this run if done inline. Judge the shape of the work, not its length."""


def execute(item):
    """Do the next piece of the work and return its result.

    Reach a model through the model-completion capability for a scoped one-shot judgment."""


def verify(result):
    """Confirm what was produced.

    Read it back, check the exit code, count the results, see the test pass.

    An outcome measure that does not move is a suspect too, not only the work. Ask what would change
    the number and whether anything in this routine can. It cannot when no step sets the status it
    counts, when a throttle or a gate defers the work behind it, when its window opens only at a
    later date, or when its label names what the source cannot tell apart. Then make the number
    settable, name the dated reason in the completion criteria, or say what it really counts.

    The routine's own outcome script can destroy its reading: one is recorded only when every
    declared measure is a number. So it prints every declared id every run, zero included, never a
    partial object. A `count` measure is a running total unless its label says otherwise; one that
    falls is not counting a total.

    A measure is declared together with what computes it, in one change and in this order: the step
    that records its input, the script that prints its id, the contract entry. Declared first, it
    discards the readings of every other measure. The same order holds for a measure proposed for
    another routine's contract.

    At least one measure counts what the principal receives (the reply, the interview, the
    decision), not what the routine emitted: a count of its own activity reads zero when a healthy
    subject needed nothing and reads well while nothing comes back. Where the good result is the
    absence of something, declare that absence as a level to be held low."""


def batches(work):
    """Split large work into disjoint chunks for parallel child runs (one prompt each)."""


def collect_children():
    """Watch the children through to their exits and fold in what they hand back.

    Every child hands back a summary, plus any files it wrote into its own artifacts/ — the
    engine copies those to artifacts/from-sub-<n>/ and names them when the child finishes. Read
    what you need from there before finishing; a child's context is gone once it exits.

    A helper the deliverable's own documentation names is part of the deliverable. Only artifacts/
    comes back, so a checker or a generator a child describes is written where the deliverable
    lives, at a path the brief names; otherwise the document says what was checked and names no
    script."""


def update_state():
    """Bring the state files a later run reads up to date: what was delivered and SINCE_MARKER.

    Advance the phase to 'wrap-up' once the routine's FINISH LINE is reached (the operator's own
    terms for when this ROUTINE is finished, shown in the digest), so the next fire closes the job
    out instead of looking for more.

    A file under state/ is one a later run reads, under a stable name overwritten in place;
    anything only this run needs is written outside state/ or deleted before finishing. A date
    or a record id in a state filename marks a file no later run will read: the next run
    computes a new name and looks for that one."""


def wrap_up():
    """Terminal phase — the routine's finish line is reached and this is the closing run.

    Do three things and nothing else: VERIFY the DELIVERABLE one final time against the primary
    source (never against your own state files), TELL the user in plain words where it lives and
    how to reach it, and FINISH with the outcomes you prove accounted as met. Start no new work,
    draw nothing new from SOURCES, and open no new question."""
    return finish("ok", "Goal reached: deliverable verified, and where it lives.")


if __name__ == "__main__":
    main()
