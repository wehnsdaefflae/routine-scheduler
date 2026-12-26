"""The DELIVERY CHANNELS an inbox message can arrive on — `via`, and the policy it decides.

`via` is not a label but a switch three subsystems read: when a message is consumed, whether the
reap counts a user talking to a finished run, and whether a surface offers it as the user's own
text. The set is CLOSED, and `inbox.file_message` refuses a channel it does not know.
"""

from __future__ import annotations

#: The channels that mean "the user is talking to THIS run": the conversation composer and the
#: run page. The post-finish sweep re-opens a finished run only for these — a machine delivery
#: waits for the run's next leg instead of buying one.
USER_MESSAGE_VIAS = ("conversation", "web", "web-converse")

#: What a LIVE run may consume at a turn boundary, and what a RESUMED leg's boot drains: the
#: user talking to this run, plus the results of work this run itself started (a detached task,
#: a branch's hand-back, a one-shot's fire text) and an oversight directive, which would arrive
#: after the drift it corrects if it waited. Everything else is for the routine's NEXT FRESH
#: run and is consumed only by its boot.
LIVE_MESSAGE_VIAS = (*USER_MESSAGE_VIAS, "background", "branch", "schedule_once",
                     "oversight")

#: The closed set. "" is the routine page's queued message: the operator typing with no surface
#: of its own to name.
VIAS = frozenset({
    "",               # the routine page's queued message
    "conversation",   # the conversation composer
    "web",            # the live run view, and a held reply to a blocking ask
    "web-converse",   # the run view's converse box
    "web-audit",      # self-audit feedback and decisions
    "report",         # a sibling routine's addressed report
    "background",     # a detached task's result, and the reap's recovery note
    "branch",         # a forked conversation's hand-back
    "trigger",        # a configured event's text
    "schedule_once",  # a one-shot fire's provenance
    "pending",        # the outcome of a queued proposal or of an owed obligation
    "oversight",      # an escalation rung's directive, binding the run below
    "hook",           # another run of this run TREE speaking (parent↔child)
})

#: The channels whose freight a MACHINE authored. Everything else on `VIAS` is a person at a
#: console, and only that counts as the user having spoken.
MACHINE_VIAS = frozenset({"report", "background", "branch", "trigger", "schedule_once",
                          "pending", "oversight", "hook"})


def delivery(via: str, *, live: bool) -> str:
    """When a message on this channel is read: `mid-run`, at the next turn of the run that is
    `live`, or `next-run`, by the next fresh run's boot — the word a page tells its sender.
    """
    return "mid-run" if live and via in LIVE_MESSAGE_VIAS else "next-run"


def user_authored(via: str) -> bool:
    """Is freight on this channel the USER talking? The one answer, for every consumer."""
    return via not in MACHINE_VIAS


#: What a mid-run injection is LABELLED as in the prompt, by channel: "USER MESSAGE" on a
#: machine's words names the wrong sender.
INJECTED_LEADS = {"hook": "HOOK (injected mid-run)"}
DEFAULT_INJECTED_LEAD = "USER MESSAGE (injected mid-run)"


def injected_lead(via: str = "", *, report: bool = False) -> str:
    """The lead line for one injected message. `report` is a flag rather than a channel: a
    delivered report is recognised by its `report` key, not its via.
    """
    if report:
        return "REPORT (injected mid-run)"
    return INJECTED_LEADS.get(str(via or ""), DEFAULT_INJECTED_LEAD)


def injected_message(text: str, *, report: bool = False, via: str = "") -> str:
    """One rendering for a mid-run injected message. The live and the replayed prompt must read
    identically, or a resumed leg's prefix differs from the leg that wrote it and misses the
    provider's cache.
    """
    return f"{injected_lead(via, report=report)}:\n{text}"
