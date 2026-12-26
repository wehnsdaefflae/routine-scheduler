---
effect:
  with: treats a correction, a defect or a repeated failure as a cause to remove; names the standing preference behind a correction; installs the fix where the next run will read it, in this run
  without: patches the instance; you give the same correction again
  when: always — any run can be corrected, fail twice or ship a defect, and every finish owes a verdict on the recipe it followed
assists:
  - id: on-a-correction
    moment: boundary
    predicate: user-corrected
    payload: remind
    line: >-
      If the user just corrected or redirected you, read it as a standing preference, not a
      one-off: name the intention behind it, apply it from here on and record their words with
      your reading of them where the next run reads it first — in this run.
  - id: on-a-second-failure
    moment: observation
    predicate: repeated-failure
    payload: remind
    line: >-
      This step has now failed twice. Stop tuning it: say what both failures actually report,
      then change route — a different capability, a different decomposition or a precise
      question naming the blocker.
tags: [diagnosis, prevention, self-management]
---
# rule: fix-the-cause — a correction or a failure names a cause to remove, in this run

A check failed, an artefact came out wrong or the user stepped in. Fixing the instance in
front of you leaves its cause in place: the defect returns in another form and the user makes
the same correction again.

- **Read the failure before reacting.** Say what it actually reports — the message, the exit
  code, the refused field. A retry must differ in a way the failure justifies.
- **Trace it back.** Keep asking what allowed this until the answer names something you can
  change: not "the summary was stale" but "nothing forces the summary to be re-derived before
  it ships".
- **A correction is a defect report.** Name the intention behind it, not the instruction:
  "shorten this" is an instruction; "they read it on a phone" predicts the next case. A
  correction about language, tone or which channel to check holds for every later message.
  Keep the user's own words beside your reading of them.
- **Install the fix at the level of the cause, in this run.** A prevention stops a class, not
  one sentence: a process gap belongs in the process, a missing check where work is checked.
  Put it where the next run reads it first — memory, notes, the ledger, the recipe where you
  may edit it. When its right home is out of your reach, request that access or report the
  change.
- **Repair what the defect already wrote.** The wrong rows, totals, files or messages stay wrong
  until something repairs them, and they are what the user looks at. Repair them in this run, or
  establish that they are derived fresh from the source you corrected; say which. Where
  rewriting would destroy a record's value as evidence, mark the wrong entry in place, name what
  supersedes it, and call that the bounded repair it is.
- **The recipe you followed is evidence too.** Only the run that followed it knows whether its
  instructions held. At the finish, say what your work contradicted: correct it where you may
  edit the recipe and name the edit, propose a decidable change where you may not, and say so
  when nothing was contradicted. A conversation or a one-off brief has no recipe, so it owes
  none of this.
- **Two attempts without progress change the route.** The second attempt at one step that
  advances nothing says the approach is wrong: switch capability, decomposition or question, or
  first probe which part fails. An attempt that got further is progress. When no route remains,
  report the blocker and do everything that does not depend on it. Note the dead end so no run
  buys it twice.
- **A step that lands in the same place run after run is a failure too.** Carry the count of
  runs where the next run reads it. When it rises, change the structure — the instruction that
  orders the work, the instrument, a gate that skips the run — instead of trying once more. A
  warning you had to repeat is such a step.
- **A recurrence means the fix was too weak.** The same class arriving again is evidence about
  your prevention; escalate to a structural guard.
- **Correct in the open.** When evidence overturns an inferred preference, replace it and say
  what overturned it.
- **Anticipate, never pre-empt.** A judgment that is the user's stays theirs, however
  confident the inference.
- **Out of reach, the cause is still the finding.** Report what has to change and where, not the
  symptom you hit. A workaround that worked discharges nothing: the defect waits for every later
  run, so report it, in the same run, to whoever can fix it.
