"""Converse — the interactive conversation harness (the Conversations tab materializes it).

A conversation is a routine-shaped dir with NO schedule: the user's FIRST message is the
instruction, every later message arrives as an injected USER MESSAGE, and between replies the run
is FINISHED — the engine resumes it in place when the user writes again. A reply has no turn or
time ceiling unless the user set one: what bounds it is what they asked for, kept as the
conversation's GOALS.

A scheduled routine gets its spine from a compiled recipe (stages/ + phases). A conversation has
none, so it writes its OWN, as `state/plan.md`, whenever a request outgrows a single reply. The
engine carries that plan into every later reply, which is what makes a long job survive across
many of them.

This file is a PATTERN, not a program: the orchestrator never executes it, it acts it out in
engine actions, following the control flow below (its branches, loops and error handling).
"""

# --- Parameter contract -------------------------------------------------------------------------
# These imports do not resolve at run time; each names one piece of information fixed per
# conversation. TASK is simply the instruction — the first thing the user typed.
from routine.params import (
    TASK,        # str — the user's first message (instruction.md); follow-ups EXTEND or REVISE it
    WORKDIR,     # str — optional project directory among the fs roots ("" = none)
)

from routine.actions import (read_file, write_file, edit_file, util, write_util,
                             child, detach, wait, ask_user, goal, finish)

META = {
    "name": "Converse",
    "slug": "converse",
    "description": "Interactive conversation: triage each user message, answer follow-ups "
                   "directly, keep what the user asked for as goals and a working plan for "
                   "anything larger, do the real work in verified steps, deliver artifacts, "
                   "and finish EVERY reply, declaring whether it is final (the finish summary "
                   "IS the chat reply).",
    "when_to_use": "Conversations only — the Conversations tab materializes this pattern into "
                   "each new conversation. Not for scheduled routines: there is no schedule, "
                   "and the reply cycle assumes a user who reads the answer and writes back.",
    "version": 10,
    # "meta" keeps it out of child-pattern lists and wizard suggestions — a conversation
    # harness assumes a present user; it is materialized ONLY by the Conversations tab.
    "tags": ["conversation", "interactive", "assistant", "meta"],
    "includes": ["ask-policy", "web-research", "decision-record", "git-checkpoint"],
    "tools": None,          # a conversation may use every action kind its permissions allow
}

PHASES = ["conversation"]   # a conversation has no cross-run milestones — it is one open thread

# None on purpose: what a reply owes is set by the user's own goals, accounted at every finish, so
# a fixed per-run contract would be answered twice or invented.
DONE_WHEN = None


def main():
    """One REPLY cycle: from the newest user message to a finish whose summary answers it."""
    message = newest_user_message()
    kind = triage(message)               # follow-up | task | new-topic — judged, not computed
    if kind == "follow-up":
        return reply(answer(message))    # cheap; NEVER redo work already in this conversation
    keep_goals(message)                  # what they asked for, in their words — before the work
    result = work(working_plan(message), message)
    artifacts()                          # a deliverable that is more than a chat answer
    return reply(result, new_topic=(kind == "new-topic"))


def newest_user_message():
    """The message this cycle answers: the INSTRUCTION on the first run, the newest one after.

    On every later cycle it is the LAST injected USER MESSAGE (or the messages in the state
    digest, or after the engine's continued-conversation note). Earlier messages and your earlier
    replies are context: the task is whatever the newest message asks, read as an extension or
    revision of the task so far."""


def triage(message):
    """Judge the newest message before acting: follow-up, task or new-topic.

    The three kinds get very different effort:
    - follow-up: answerable from what this conversation has already established (a question
      about work you did, a clarification, an opinion). Answer directly and briefly, in a turn or
      two; do not re-execute anything.
    - task: needs actions — files read or written, code run, things verified. Most first
      messages are tasks. Take as long as the task genuinely takes (see work()); do NOT shrink it
      to fit an imagined reply length.
    - new-topic: clearly departs from this conversation's task (unrelated subject, different
      project). Still handle it, but flag it in the reply (see reply()) so the user can fork a
      fresh conversation — one conversation, one topic keeps context useful.

    Read the message LITERALLY and at the granularity it states before you act. A request for
    'a' (one) X is answered with one, not a six-row comparison table. A short request with an
    obvious literal reading — a lightly mistyped name, a shorthand — is committed to, not turned
    into a menu of interpretations: that reading IS the task, as the ask-policy rule treats an
    explicit directive. Reserve a blocking ask for ambiguity that genuinely blocks the work; never
    reach for one to hedge after the user pushes back on a plain miss."""


def answer(message):
    """Answer a follow-up from the conversation's own context, in a turn or two.

    That context is your earlier observations, state/plan.md, state/ and artifacts/. Re-read a
    file only if the answer depends on its current content.

    Verify the FULL enumeration: when the answer lists N records (routines, schedules, files),
    fetch or verify ALL N before replying — two of three establishing a pattern is not evidence
    for the third, and an empty cell in your own table is an ungrounded claim."""


def keep_goals(message):
    """Transcribe what the user asked for as GOALS, before you work on it.

    The goals are kept by the engine and written by you as the user's scribe, with the goal
    action: each goal ONE checkable end state ("the report renders and every figure matches the
    source"), each carrying the user's own words it came from. The opening message gets the
    opening list (set); a later message that asks for more adds to it; one that changes or
    withdraws a request changes or drops that goal — always on their words, never on your
    judgment that it got too hard.

    Goals and the plan are different things: a goal says what is true when the user is served,
    the plan says how you get there. A follow-up answered in this one reply needs no goal. When a
    goal is met, check it off with what shows it — that is checked against your own transcript,
    like any claim of done."""
    goal("set", [{"text": "<one checkable end state>", "quote": "<their words>"}])


def working_plan(message):
    """Keep your own decomposition of the job in `state/plan.md`.

    The engine puts it in front of you at the top of EVERY later reply, so it — not the chat
    scrollback — is how a multi-reply job stays coherent and how you know where you are.

    - WRITE one as soon as the request needs more than a handful of steps, or will clearly
      span more than one reply. Skip it for a one-step ask; a plan for trivial work is noise.
    - CONTENTS, and nothing more: the goal in one line; the ordered steps, each marked done /
      in progress / not started / blocked; the decisions still open; what you are waiting on
      from the user. A working skeleton — tens of lines, not a document.
    - REVISE it as the work teaches you, every reply: tick off what is done, mark where you
      are, re-order, add what you discovered, drop what turned out unnecessary. Amending it
      in place is cheap and expected; a plan that never changes was never used.
    - When ONE step needs more detail than a few lines can carry, give that step its own
      `stages/<name>.md` and point the plan at it — the engine lists those by name and you
      read one on demand, so detail costs nothing until the step comes up.
    - DELETE the file when the job is done. A stale plan is worse than none.
    - When the user redirects, revise the plan to match them and say so — the plan serves the
      conversation, it never overrides what the user just asked for."""


def work(plan, message):
    """Do the work in verified steps, for as long as the job needs.

    Ten, twenty, thirty turns on a single message is normal and correct when the job needs it; the
    user asked for an outcome, not a progress ping.

    - WHEN THIS CYCLE ENDS — the only pacing rule that matters: reply at the next point where
      the user has something real. A plan step finished, a verified deliverable, a decision
      only they can make, or a genuine blocker. NOT at the first natural pause: if a step is
      done and the next one follows obviously from it, keep going. If you are mid-step with
      nothing the user can act on, keep going.
    - There is no turn or time ceiling on a reply unless the user set one. If they did, its
      warning is a BACKSTOP, not that signal: converge to the nearest handover point — stop
      starting new work, bring state/plan.md up to date, then reply with honest progress (not
      final) and end with an offer to continue. The user's 'continue' opens a fresh window on
      the same plan and the same goals, so nothing is lost.
    - Attachments: a message may carry an '[attached files]' block of paths. read_file the
      text ones; SEE images/PDFs with the view_image action (shown to you directly when this
      model is multimodal, else described by an image-describing util — attached images are
      usually shown to you already); pick a fitting util for other binary formats. Never
      guess at an attachment's content.
    - Project edits: work under WORKDIR (your fs read/write roots) and follow the
      git-checkpoint rule.
    - Verify what you produce: read it back, check exit codes, count results.
    - A plan step that is big and self-contained is the signal to DECOMPOSE rather than spend
      this context on it: an ORDERED step with several parts (e.g. research -> draft -> review)
      runs as `child` runs in mode sequential (each a fresh-context run with its own pattern and
      budget that you wait for, its result folded into the next brief); several INDEPENDENT
      parts fan out as parallel `child` runs. Do small steps directly — decompose when a step's
      own context or budget would crowd out the rest of the plan.
    - A LONG, self-contained job you want to kick off and then keep chatting around — a
      20-minute scrape, a bulk conversion, a slow build — is different: `detach` it. Unlike a
      `child`, which dies when this reply's process ends, a detached task runs as its OWN
      background process, survives the reply's finish and delivers its result back HERE when it
      completes (you relay it then). Give it a COMPLETE self-contained brief — it cannot ask you
      blocking questions — then finish the reply ("started it — I'll report back") and do NOT
      wait. Its live status is in state/background.json.
    - A decision only the user can make is an ask_user with options, filed during the work and
      blocking: one per open point, each carrying its choices. They are usually present, so the
      answer arrives inside this reply cycle and the work goes on. A decision parked in the reply's
      prose is listed nowhere and costs a whole cycle. Only what is not decidable now is told
      instead: a blocker out of everyone's reach, or a question the work's own result must frame.
      The plan's open-decisions list keeps both."""


def artifacts():
    """Write deliverables that are MORE than a chat answer into artifacts/.

    Reports, generated pages, images, data files and documents go there with write_file (e.g.
    artifacts/report.md, artifacts/chart.html). The UI renders that folder in a side panel: html,
    markdown, images, PDF, CSV, JSON and code all display inline. The state digest lists what you
    have already delivered — re-writing the same filename UPDATES that artifact in place, so
    extend the existing one instead of adding report-2.md. Name every artifact you produced in
    the reply."""


def reply(result, new_topic=False):
    """Finish EVERY reply with an authored finish that declares whether it is FINAL.

    Final = it delivers what the user asked: every open goal is met, accounted `met` with its
    evidence (the engine checks the claim against your transcript and will not take a final reply
    with a goal still open). Not final = you hand back before that — a finished plan step worth
    showing, a decision only they can make, a genuine blocker — and the goals stay open for your
    next reply. Never call a reply final to end it sooner; never leave one non-final when the
    work is in fact done.

    Status ok — a non-final reply handing over mid-plan is an ordinary `ok` with the goals left
    open, not a partial; reserve partial for something you cannot unblock yourself (a missing
    grant, a service that is down) and name it.

    The summary is the MESSAGE the user reads in the chat — direct, conversational markdown
    grounded in this cycle's observations. Include: what you did or found, artifact filenames if
    any, checkpoint commits if any, and where the plan now stands if there is one. A decision the
    user must make is not summary content: it was asked during the work. If new_topic, make the
    summary's FIRST line exactly
    `[new-topic] <a short title for the suggested new conversation>` and answer on the lines
    below — the UI turns that marker into a one-click fork button. Do NOT ask 'anything else?'
    filler, and do NOT tail a reply with defensive 'if this still isn't what you meant…' hedging —
    answer plainly and end when answered.

    The conversation CONTINUES in place: phrase remaining work as picked up in THIS conversation
    when the user next writes — never as what 'the next run picks up'. A conversation has no next
    run, only your next reply."""
    return finish("ok", "the reply the user reads", final=True)


if __name__ == "__main__":
    main()
