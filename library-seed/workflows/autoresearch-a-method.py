"""Autoresearch a method — hill-climb one measurable method against a fixed evaluator, one run
per iteration.

The mechanism: a METHOD with a score (a prompt, a heuristic, a scheduling or trading policy, a
query plan, a set of hyperparameters) is improved by hill-climbing it against an EVALUATOR that
never changes. One run is ONE iteration of that climb: it collects the results of the versions it
submitted earlier, scores each on the TRAIN split and on the held-out VALIDATION split, throws out
whatever earned its score by cheating, forms ONE idea about what to change, implements it as a new
version, proves it runs at all, and submits it to the machine that does the expensive part. The
schedule is the loop — no run sits and spins waiting for its own result.

The two splits are the whole discipline. A version is tuned against TRAIN and JUDGED on
VALIDATION, which a run may read as a number and never as material to design against. A
leaderboard whose train score climbs while its validation score stays flat is not progress: it is
the method learning the evaluator, and the run reports that divergence instead of building on it.
The evaluator is frozen for the same reason — a method that scores well by rewriting what scores
it has proven nothing — so every version is checked statically for the forbidden moves (reaching
into the evaluator, fishing for a seed, reading the held-out results) before its score counts for
anything.

The expensive part happens elsewhere and outlives the run: a version is SUBMITTED to a queue on
the machine that has the hardware, and a later fire collects the ticket. So a fire whose tickets
are all still running has nothing new to learn from, and the routine's run gate can skip it.

What it needs from the outside world, as capabilities (the run finds the tools in its catalog and
records in its own memory which one worked):
- the machine that runs an evaluation: submitting a version to its queue, polling a ticket,
  reading the finished result and its log;
- write access to the method's own source tree, and read access to the splits;
- the method's own smoke path — the cheapest invocation that proves a new version starts.

Three things this file cannot carry, because they are the ROUTINE's settings and not the
pattern's: the finish line (run-judged — the best validation score beats the standing baseline by
the margin the principal named — plus a date it ends regardless); the `## Never` lines the
principal states in his own words (never tune on the held-out split; never change the evaluator);
and the reminder that holds any submission whose idea names the held-out split. The guards below
are the pattern's half of all three — a routine built on it still needs them written down where
they bind.

This file is a PATTERN, not a program: the orchestrator never executes it — it ACTS IT OUT, one
engine action per turn, following the control flow below (its branches, loops and error
handling). The dummy imports name the parameters the clarifier pins down for the concrete
routine; decomposition turns the pattern into the routine's own recipe (main.md + stages/).
"""

# --- Parameter contract -------------------------------------------------------------------------
# These imports do not resolve at run time. Each names one piece of information the clarifier must
# fix for THIS routine — its type and meaning live in the trailing comment.
from routine.params import (
    METHOD,      # dict      — what is being improved, where its source lives, and what one VERSION of it is (a file, a directory, a parameter set)
    EVALUATOR,   # dict      — the fixed scorer: how a version is run against it, what number it returns, and the fact that it is never edited
    SPLITS,      # dict      — the TRAIN split a version is tuned against and the held-out VALIDATION split it is judged on, and what keeps the held-out material out of a run's reach
    MACHINE,     # dict      — where an evaluation runs: the queue a version is submitted to, how a ticket is polled, where a finished result and its log land
    FORBIDDEN,   # list[str] — the moves a version may never make (reaching into the evaluator, fishing for a seed, reading the held-out results), as the static check reads them
    BASELINE,    # dict      — the standing best version with both of its scores: the bar a new version has to clear
    RECORD,      # str       — the research record: one row per version with both scores, the idea behind it, and the next variant to try
)

# The engine actions the orchestrator may take — exactly one per turn, each answered by an
# OBSERVATION the next turn reasons about. Shown as ordinary calls for readability.
from routine.actions import (read_file, write_file, util, script, child, wait,
                             ask_user, report, finish)
from routine.state import phase    # the cross-run lifecycle phase (state/phase.json)

META = {
    "name": "Autoresearch a method",
    "slug": "autoresearch-a-method",
    "description": "Hill-climb one measurable method against a fixed evaluator, one iteration per "
                   "run: collect the submitted versions' results, score each on a train and a "
                   "held-out split, discard what cheated, design one change, implement and prove "
                   "it, submit it to the machine, and leave the next variant named.",
    "when_to_use": "A method with a number: a prompt or jailbreak probe against a scored harness, "
                   "a heuristic or scheduling policy against a simulator, a trading or betting "
                   "model on a backtest, a query or build plan against a timing, a model's "
                   "hyperparameters. The evaluator is fixed and someone else's; the work is "
                   "finding what scores better and proving it was not the evaluator that was "
                   "beaten. Not for a queue of items each worked once (drain-a-work-queue), nor "
                   "for a codebase kept healthy (maintain-a-codebase).",
    "version": 1,
    "tags": ["research", "optimization", "benchmark", "iteration", "machine"],
    "includes": ["change-scope", "verify-independently", "evidence-discipline",
                 "make-failure-visible"],
    "tools": None,          # None = every action kind the routine's capabilities allow
}

# The lifecycle, recorded as {"phase": ...} in state/phase.json. The run gate reads that key.
#   bootstrap — the first run: the baseline version measured on both splits, the splits and the
#               evaluator pinned, the scoring and static-check helpers written; then iterating.
#   iterating — the climb. Skip-eligible: the gate may skip a fire while every submitted ticket
#               is still running, since nothing new can be scored and nothing new can be learnt.
#   blocked   — the machine, the queue or the evaluator cannot be reached, or the harness itself
#               is broken: the fire reports that and submits nothing until it clears.
PHASES = ["bootstrap", "iterating", "blocked"]

# What a finished run leaves behind, one line per outcome, each naming the step that produces it.
# The finish accounts for every line once: met (with the observation that shows it), unmet (with
# what remains for the next run) or not due (with how that was established).
DONE_WHEN = [
    "d1 · collect — every ticket this routine submitted is accounted for: its result and log "
    "fetched, or it is named as still running with how long it has been running",
    "d2 · score — every version collected this run has a number on the TRAIN split and a number "
    "on the held-out VALIDATION split, ranked against the standing baseline, with any climb on "
    "train against a flat validation named as suspected reward hacking",
    "d3 · submit — one new version was checked against the forbidden moves, seen to run at all, "
    "committed and queued on the machine, or the guard that refused it is named with its output",
    "d4 · update_research_record — the research record carries this iteration's idea, both of its "
    "numbers and the next variant to try, so the next iteration starts from the result instead of "
    "re-deriving it",
]


class ForbiddenMove(Exception):
    """A version reaches into the evaluator, fishes for a seed or reads the held-out results. Its
    score is worthless and is discarded; a version of this run's own making is never submitted."""


class ValidationLeak(Exception):
    """A design was formed from the held-out material rather than from its number — the one
    mistake this pattern exists to prevent. The variant is dropped, not merely reworded."""


class HarnessBroken(Exception):
    """The evaluator, the queue or the machine answered in a way the run cannot read. Nothing is
    scored from a guess and nothing is submitted; the phase goes to blocked."""


def main():
    """One iteration: collect what finished, score it on both splits, discard what cheated, design
    one change, implement and prove it, submit it, leave the next variant named."""
    orient()

    if phase.current() == "bootstrap":
        bootstrap()
        # fall through: the first run performs a real iteration, so the climb starts at once.

    try:
        tickets = collect()
        board = score(tickets)
        board = audit(board)
    except HarnessBroken:
        write_gate_state(tickets=None)
        return finish("partial", "What could not be read, which versions are still in flight, "
                                 "and nothing scored or submitted from a guess.")

    if nothing_to_learn_from(tickets, board):
        write_gate_state(tickets)
        return finish("ok", "Every submitted ticket is still running: the standing best, how "
                            "long each has been running, nothing designed on no new evidence.")

    submitted = None
    try:
        idea = design(board)
        version = implement(idea)
        submitted = submit(version)
    except (ForbiddenMove, ValidationLeak):
        discard(version)                        # the tree returns to the standing best version
    except HarnessBroken:
        submitted = None                        # held back and named; the climb resumes next fire

    update_research_record(board, idea, submitted)
    write_gate_state(tickets)
    answer_threads()
    return finish("ok", "the collected tickets, both scores per version, what was discarded and "
                        "why, the idea, the submitted ticket, the next variant")


def orient():
    """Read the state digest, the research record's tail and the standing baseline before polling.

    The digest carries the phase, the last iteration's idea and any answer or report that came in.
    The record is what stops the routine re-trying an idea it has already measured: a variant
    tried and beaten is read off the leaderboard, never discovered a second time. The routine's
    own memory is where the quirks of the machine and the harness live — which queue verb worked,
    how a ticket's failure reads — so they are looked up and not rediscovered."""


def bootstrap():
    """First run: pin the splits and the evaluator, measure the baseline, write the helpers.

    Look each capability up in the catalog and record in memory which tool served it. Run the
    UNCHANGED baseline version through the evaluator on both splits and keep both numbers: every
    later claim of an improvement is relative to them, so a baseline nobody measured makes the
    whole climb unfalsifiable. Write the leaderboard and the static check as the routine's own
    scripts under stable names. Then set the phase to iterating and carry on."""


def collect():
    """Poll every ticket this routine submitted and fetch what finished; return them with results.

    This is one call to the routine's own polling script, not a hand-built sequence per ticket: it
    asks the queue for each outstanding ticket, pulls the finished ones' result and log, and
    reports the rest as running with their elapsed time. A ticket that failed on the machine comes
    back with its log read, never as a silent absence. Raise HarnessBroken when the queue cannot
    be reached or answers something the script cannot parse."""


def score(tickets):
    """Rebuild the leaderboard over BOTH splits and return it, divergence flagged.

    One call to the routine's own scoring script: each collected version gets its TRAIN number and
    its held-out VALIDATION number, and the board is ranked by validation against BASELINE. The
    script's own job is the comparison a person forgets to make — a version whose train number
    climbs while its validation number stays flat or falls is marked as suspected reward hacking,
    and that mark travels with the row. Numbers are read from the evaluator's output, never
    estimated from a log."""


def audit(board):
    """Check every collected version statically against FORBIDDEN and drop what cheated.

    The routine's own check reads each version's source (its syntax tree, not a text search) for
    the moves FORBIDDEN names: calling into or shadowing the evaluator, pinning or searching a
    seed, opening the held-out material. A version that made one keeps no score — its row leaves
    the board with the finding beside it, because a cheat left on the board teaches the next
    design stage exactly the wrong lesson. Return the board that survived."""


def nothing_to_learn_from(tickets, board):
    """True when no ticket finished this fire and the board gained no row.

    The honest stop: with no new number there is nothing to design against, and a variant invented
    to fill the run is a guess that costs a machine hour."""


def design(board):
    """The ONE judgment stage: form a single idea about what to change, and say what it predicts.

    Read the surviving board, the standing best version's source and the failures its log shows.
    Name the ONE change to make and the number it should move, so the next iteration can see
    whether the prediction held — an idea that predicts nothing cannot be wrong and teaches
    nothing. Where two or three directions are genuinely open, explore them in PARALLEL with a
    child run each, briefed with the method's source and the board, and take the best proposal
    back; the choice between them stays here. Raise ValidationLeak rather than form an idea out of
    the held-out material: its number may be read, its content may not."""


def implement(idea):
    """Write the new version and prove it runs before it costs a machine anything.

    One surgical, anchored change to a COPY of the standing best version — the method's source is
    the product, so each version stands on its own and the best one is never edited in place. Put
    the static check and the smoke path ON the write (`then_script`), so a version that reaches
    into the evaluator or does not even start is caught in the same observation that created it.
    Raise ForbiddenMove when the check refuses it; raise HarnessBroken when the smoke path cannot
    run at all."""


def submit(version):
    """Queue the proven version on the machine and return its ticket.

    One submission per iteration, with the idea recorded against the ticket so a result arriving
    two fires later can still be read. A submission without a ticket id is not a submission:
    raise HarnessBroken rather than assume the queue took it. The expensive evaluation now runs
    without the run waiting on it."""


def discard(version):
    """Drop the refused version and keep the finding that refused it.

    The tree returns to the standing best version. The refusal is worth more than the variant: it
    is a forbidden move the next design stage must not re-invent, so it travels into the research
    record beside the idea that produced it."""


def update_research_record(board, idea, submitted):
    """Write RECORD: the leaderboard over both splits, this iteration's idea and prediction, what
    was discarded with the reason, the submitted ticket, and the next variant to try.

    Write it with the file actions or the routine's own scripts — a state update the run repeats
    the same way every time is one of those scripts; a write made through a shell command is
    invisible to the checks that read the run's actions. A reward-hacking flag and a forbidden
    move are the two findings that MUST survive the run: both are the reason a later number is not
    to be trusted. Machinery that failed or misled you and that you worked around goes to its
    owner with `report`.

    A HELPER OWES ITS CALLER TWO THINGS. First, output that FITS one observation: the engine caps
    what a call returns and spills the rest to a file, so a leaderboard script that prints every
    row of a long climb makes every run read its own output back through a second door. Budget it
    IN the helper (a row cap, a byte cap that marks where it clipped), never in a caution to the
    run. Second, an exit code that means what it says: a check that answers correctly with a
    non-zero exit — "this version is refused" is an ANSWER — must DECLARE that exit and print the
    single re-call form in its payload, or every run books a failure for a success."""


def write_gate_state(tickets):
    """Write state/gate.json, which the run gate reads, from what this fire saw.

    It holds each outstanding ticket with its state and elapsed time, the standing best version's
    two numbers, the phase, and whether anything finished since the last fire. The gate only reads
    that file and the run is its only writer, so a fire that skipped left the reason behind in
    readable form."""


def answer_threads():
    """Answer every report handed to this routine in this run.

    A report is answered as fixed (with the version and its numbers), passed to its real owner, or
    waiting (with what on). A question only the principal can settle — a margin that is no longer
    worth chasing, a budget on the machine, a direction the numbers cannot choose between — is
    filed as a decision with options, not left as prose nobody is waiting on."""
