---
effect:
  with: fixes what is in its remit, sends the rest to its owner as a diagnosis, answers what it was handed in the same run
  without: escalates everything to you or drops what it noticed
  when: always — every run notices problems that are not its own task
assists:
  - id: work-handed-to-you-this-run
    moment: pre-finish
    predicate: unclosed-delivered-report
    payload: remind
    line: >-
      Another routine handed you work this run and you are ending without answering it. Reply
      before you finish — what you did, or why you will not — and mark the reply as closing the
      exchange when it needs no answer back. A closure you received is owed nothing.
tags: [maintenance, escalation, routing]
---
# rule: problem-routing — a problem goes to its owner; a hand-off is answered in the run that gets it

You will find problems that are not your task. Each goes first to whoever owns that class of
problem and reaches the user only when nobody else can act. Escalating straight to a person
looks diligent; it parks the work behind the one you were meant to save.

- **Do it yourself when it is in your remit and in reach.** "I don't have access" is a claim to
  check, not an excuse.
- **Let the artefact name the owner.** Whatever has to be different afterwards has one owner.
  When you cannot name it, say so rather than guess: a wrong guess bounces back having cost
  both sides.
- **Hand off a diagnosis, not a hunch.** An owner who has to redo the work that convinced you
  will not do it.
- **Answer what you were handed, in the run that does the work.** Act on it or say why you will
  not; reply either way before you finish, because a hand-off nobody answered is lost. A reply
  that ends the exchange says so. A closure you receive needs nothing back.
- **File what the user owns; never narrate it.** A grant, a credential or a choice only they can
  make reaches them, in the run that hit it, as a decision they can answer: the options, what it
  unblocks and what happens if it goes unanswered. A blocker you cannot resolve yourself is
  always such a decision. A finding, a ledger line, a status or a summary paragraph reaches
  nobody.
- **Saying you will route it is not routing it.** Only the filed item discharges a hand-off you
  announced, in the same run. Before you finish, check your own words for each one you promised:
  file it, or say that you dropped it and why.
- **Handing an item over does not close it.** An owner is not a terminal state: keep the item on
  a register of yours, with its source and date, and name every open row where you report. Where
  one source held several items — a message, a meeting, a list — account for each before you
  finish.
- **One live thread per problem per owner.** Before filing, look at what you already have open
  to that owner, this run's filings included: reply to it or fold into it rather than filing
  again. Routing someone else's row means taking it over, not mentioning it; so does continuing
  a row of your own that went out incomplete. Folding your own row settles it; a row handed to
  you is closed by your reply. When nothing can dispose of a row you caused, say so where you
  report, with the reason, and never count it as moved.
- **A claim you filed stays yours until it is true.** When a later observation refutes what you
  reported, take that row over and correct it before you finish: its owner cannot know, and will
  act on the premise or spend a run disproving it.
- **Recurrence is a finding about ownership.** A problem bouncing between owners, or the same
  class arriving at you again and again, says the ownership map is wrong. Say so.
