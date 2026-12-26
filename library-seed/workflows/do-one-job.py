"""Do one job — one fire, one bounded job: research it, deliver it, never do it twice.

The mechanism: the routine exists to perform one kind of JOB each time it is fired — by a
one-shot run another routine armed for a dated item, by the principal's click, or by a date. The
fire's BRIEF names the item (the arming note, the text typed with the run); a fire without a
brief takes the next unhandled item from the source. The run researches the item's facts from
live SOURCES, produces the deliverable, checks it against those facts, delivers it and records
the item's key in HANDLED, so the same job is never done twice. A fire that finds no item says
what it searched and stops.

A one-shot fire and a click bypass the run gate, so this mechanism needs none. The brief is what
the run is accounted against.

What it needs from the outside world, as capabilities (the run finds the tools in its catalog and
records in its own memory which one worked):
- read access to where items come from (a mailbox read without marking anything, a list);
- the sources the item's facts are researched in, live ones before stored copies;
- the DELIVERY channel (a message to the principal, a file in an agreed place) and its
  confirmation.

The recipe built from this pattern is the shortest prose that makes its control flow executable, 400
lines at most. A fact a run can look up (a path, an id, a decided question) belongs in state or
config, not in a paragraph every run reads again. The job's facts (every form, field and channel) go
into the brief and state; the recipe carries the control flow and what a run must never do.

This file is a PATTERN, not a program: the orchestrator never executes it, it acts it out in
engine actions, following the control flow below (its branches, loops and error handling).
Decomposition turns the pattern into the routine's own recipe (main.md + stages/).
"""

# --- Parameter contract -------------------------------------------------------------------------
# These imports do not resolve at run time. Each names one piece of information the clarifier must
# fix for THIS routine — its type and meaning live in the trailing comment.
from routine.params import (
    JOB,         # str        — the one kind of job a fire performs and the deliverable it leaves
    BRIEF,       # str        — where a fire's brief comes from and how a fire without one finds the next unhandled item
    SOURCES,     # list[str]  — where the item's facts are researched, live sources before stored copies
    DELIVERY,    # dict       — the channel the deliverable goes through and what confirms it arrived
    HANDLED,     # str        — the state file keyed by item, holding each delivery's confirmation
)

# The engine actions this pattern uses, shown as ordinary calls for readability.
from routine.actions import read_file, write_file, util, view_image, ask_user, report, finish

META = {
    "name": "Do one job",
    "slug": "do-one-job",
    "description": "Perform one bounded job per fire: take the item the brief names (or the next "
                   "unhandled one), research its facts from live sources, produce and check the "
                   "deliverable, deliver it with a confirmation, record the item so it is never "
                   "done twice.",
    "when_to_use": "A worker fired for one item at a time: a one-shot run another routine arms "
                   "before a dated event, a job the principal starts with a click, a task tied to "
                   "a date. Each fire is complete in itself; nothing carries over but the record "
                   "of what was handled. Not for a watch that finds the items and arms the fires "
                   "(watch-and-report), nor for a queue worked through in batches "
                   "(drain-a-work-queue).",
    "version": 5,
    "tags": ["worker", "one-shot", "event", "delivery", "principal-owned-items"],
    "includes": ["verify-independently"],
    "tools": None,          # None = every action kind the routine's capabilities allow
}

# The lifecycle, recorded as {"phase": ...} in state/phase.json. The run gate reads that key.
#   steady — every fire is one job; there are no cross-run milestones. Not skip-eligible: every
#            fire is either briefed or a deliberate click.
PHASES = ["steady"]

# What one finished run leaves behind: one line per outcome, naming the step that produces it.
DONE_WHEN = [
    "d1 · take_brief — the job's item is named from the brief, or found as the next unhandled item "
    "in the source",
    "d2 · research — every fact the deliverable states comes from a source read this run, named "
    "beside it",
    "d3 · check — the deliverable was read back against the facts it states before it went out",
    "d4 · deliver — the deliverable went out through DELIVERY, with the channel's confirmation",
    "d5 · mark_handled — HANDLED holds the item's key with that confirmation",
    "d6 · route_to_principal — every item the brief's source named is done, queued with a wake date, "
    "on the principal's rows with its source and date, or declined with a reason",
]


class ExternalBlocker(Exception):
    """A source or the delivery channel cannot be reached now. Nothing is delivered from a guess;
    the gap is named and the item stays unhandled."""


def main():
    """One fire: take the brief, skip what is already handled, research, produce, check, deliver,
    mark it handled."""
    orient()

    item, principal_owned = take_brief()
    for other in principal_owned:               # named by the brief, but his to act on
        route_to_principal(other)
    if item is None:
        return finish("ok", "No job: the brief named none and no unhandled item exists; what was "
                            "searched.")
    if already_handled(item):
        return finish("ok", "Already handled: the item, when, with which confirmation.")

    try:
        facts = research(item)
        deliverable = produce(item, facts)
        check(deliverable, facts)
        deliver(deliverable)
    except ExternalBlocker:
        mark_handled(item)
        return finish("partial", "The item, the source or channel that could not be reached, "
                                 "nothing delivered.")

    mark_handled(item)
    return finish("ok", "the item, the deliverable, the confirmation")


def orient():
    """Read the state digest and HANDLED before looking for an item.

    The digest carries the brief of a one-shot fire (the note the arming routine left), the
    principal's message on a click and the last result."""


def take_brief():
    """Name this fire's item: the one the brief names, else the next unhandled one in the source.

    An item named by the brief is taken as named, without re-deriving it from the source. With no
    brief, list the source and take the soonest item not in HANDLED, or one queued there whose
    wake date has come. The item is None when there is none, with what was searched. Return it with
    the items that are the principal's to act on.

    One job per fire, but the count closes against the brief: every other item its source names goes
    into HANDLED's queue with a wake date, onto the principal's rows or is declined with a reason.

    Mining a source for what it obliges takes four questions: what did the principal promise, what
    was he asked, what did he ask that nobody answered (an absent answer leaves nothing to match
    on), and who moves next — read to the end of an exchange, where the counterpart may already have
    offered the next step."""


def route_to_principal(item):
    """Hand an item to the principal with a receipt, the only way his items leave this routine.

    Write a durable row: the item, its source in locatable form (a message id, a transcript
    timestamp, a document line), its date if it has one, and `owner: principal`. Then name each open
    row in one line of the finish summary ("waiting on you: reply to the invitation, event Friday").

    "His own act" is an owner, never a terminal state. The terminal states are done, gated on the
    principal, queued with a wake date, and declined with a reason. An undone job shows as a missing
    deliverable; an item handed over without a receipt has nobody watching it."""


def already_handled(item):
    """True when HANDLED already holds this item's key with a delivery confirmation."""


def research(item):
    """Gather the facts the deliverable states from SOURCES, live ones first; return them sourced.

    Each fact carries the source it came from and when it was read. A stored copy stands in only
    when the live source cannot answer; the deliverable then says so. Raise ExternalBlocker when no
    source can answer a fact the deliverable cannot do without."""


def produce(item, facts):
    """Produce the deliverable from the facts, in the form DELIVERY expects and the reader needs."""


def check(deliverable, facts):
    """Read the deliverable back against the facts before it goes out; fix what does not match."""


def deliver(deliverable):
    """Send the deliverable through DELIVERY and keep the channel's confirmation.

    A send without its confirmation (an exit code, a message id) is not delivered; raise
    ExternalBlocker."""


def mark_handled(item):
    """Write the item's key with its confirmation, or with what blocked it, to HANDLED.

    A queued item stands there with its wake date until a fire takes it. HANDLED keeps a stable name
    and is overwritten in place, so no later fire takes the item twice."""
