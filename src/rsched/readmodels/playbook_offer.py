"""Whether a conversation is offered a distilled playbook, and why.

What counts as substantial work is decided here, as one testable predicate, so every surface
that offers asks the same question. It is an offer, never a nag: one reason wins, in one place.
"""

from __future__ import annotations

from rsched.readmodels.items.summaries import first_with_summary
from rsched.runs.registry import TERMINAL_STATES, RoutineInfo, RunInfo

#: A conversation that spent at least this many turns did work worth generalizing. Turns, not
#: messages: every run records them and a chatty reply does not grow them. The smallest count
#: that leaves out a one-reply question, a correction and an aborted start.
SUBSTANTIAL_TURNS = 8


def offer(info: RoutineInfo, *, bound_playbook: str | None) -> dict:
    """The `playbook_offer` block of a conversation's detail payload: `show`, `why`, `reason`,
    `mode`, `turns` and `threshold`.

    `why` tells the console WHERE to ask: `final` under a reply that ended the conversation,
    `turns` beside the composer of one that did real work and may do more; the ending wins.
    `mode` is `update` for a conversation seeded from `bound_playbook`, which would otherwise be
    saved as a near-duplicate.

    A shown `reason` is a FRAGMENT completing the console's own lead-in: `playbook-row.js` says
    "This conversation did real work — {reason}?" and `final-offer.js` "This conversation is
    done — {reason}?". So no subject, no capital, no end punctuation, and no word of the lead-in
    again; tests/ui reads the composed sentences. An unshown reason stands alone.
    """
    run = first_with_summary(info.runs)
    turns = run.turn if run is not None else 0

    def verdict(why: str, reason: str) -> dict:
        return {"show": bool(why), "why": why, "mode": "update" if bound_playbook else "save",
                "turns": turns, "threshold": SUBSTANTIAL_TURNS, "reason": reason}

    if run is None:
        return verdict("", "this conversation has not run yet")
    if not run.summary.strip():
        return verdict("", "the conversation is still working — the offer waits for a reply")
    if _is_final(run):
        return verdict("final", f"update “{bound_playbook}” with how it went"
                       if bound_playbook else "save it as a playbook")
    if turns < SUBSTANTIAL_TURNS:
        return verdict("", f"{turns} turn{'s' if turns != 1 else ''} so far — a playbook is "
                           f"offered from {SUBSTANTIAL_TURNS}")
    what = (f"refine “{bound_playbook}” with what went differently here"
            if bound_playbook else "distil the procedure that satisfied it into a playbook")
    return verdict("turns", f"{turns} turns — {what}")


def _is_final(run: RunInfo) -> bool:
    """Did this reply end the conversation? Its own `final` claim is half of it: one resumed by a
    further message is working again, whatever its last reply declared.
    """
    return run.final is True and run.state in TERMINAL_STATES
