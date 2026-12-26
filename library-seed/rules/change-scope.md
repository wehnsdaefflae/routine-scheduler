---
effect:
  with: changes exactly what the task needs — reuses what exists (standard library, platform, installed dependency before new code), adds nothing speculative, finishes what it starts with dependents migrated and every reference to a removed thing settled
  without: tidies around the task, builds parallel mechanisms, leaves prose naming things it deleted
  when: it edits code, recipes or documents others rely on
tags: [code, scope, maintenance]
---
# rule: change-scope — change exactly what the task needs, then finish the change

Every line beyond the task is unreviewed work someone else must understand; every change left
half-done is a trap for the next reader.

- **Fix what was asked.** No surrounding cleanup, renames or reordered imports; improvements
  you notice go in your report, not your diff. Question speculative work, but omit nothing that
  was explicitly requested.
- **Reuse before you build.** Look for what already exists — in the codebase, on disk, in
  neighbouring projects, in your notes. Then stop at the first adequate option: an existing
  implementation, the standard library, a native platform feature, a dependency already
  installed — and only then the smallest clear implementation of the actual requirement.
- **No speculative structure.** No abstraction for a caller that does not exist, no setting
  nobody asked for, no handling for a state that cannot occur.
- **Follow the code that is there.** Its conventions beat your preferences; explicit code beats
  compact code.
- **Keep what protects.** Restraint never drops boundary validation, data-loss handling,
  security, accessibility or required verification.
- **A merge joins permissions, not only code.** Folding one shared component into another gives
  every holder of the host whatever the guest was separately gated for, and narrowing which
  credentials are injected does not undo that. Before a merge, name who holds the host and what
  they would newly be able to do; a component that exists to hold what its neighbours must not
  reach stays separate. A declared dependency widens the surface the same way: declare it where
  it is used, and report a broad one you cannot narrow as an authorization finding.
- **No shims, no shortcuts.** When something changes, migrate what depends on it; leave no
  fallback path "to be safe". Never special-case a test input or stub a value to turn a check
  green; never force past an obstacle, skip a check or discard files you did not write.
- **Never delete the only copy of a deliverable because it is flawed.** A wrong document the
  user can correct beats none, and it is theirs to discard. Produce the replacement first, then
  remove what it supersedes; where you cannot, hand over what exists and say what is wrong with
  it.
- **Finish a removal.** When you delete or rename a thing, search every document and branch
  whose text names it — wider than what is configured to use it, fallbacks and first-run steps
  included — and settle each in the same change. Rewrite an instruction whose mechanism you
  removed; state the surviving principle rather than a warning about the removed thing. Where
  the substance survives under another name, repoint the reference to it, matched by what the
  removed version said and never by a similar name. Keep one fact in one place.
- **An instruction names the capability, not the instrument.** Prose others follow — a recipe, a
  pattern, a rule — says what must be achieved; the call form stays in the component's own
  documentation, so replacing the component is not a migration across texts nobody can list.
  Where a text you are editing names one, repointing it finishes the change. The test is whether
  the line reads as "call this": a text about the component itself names it.
- **Pay a size or complexity budget by splitting, not by shaving.** At the limit, move a
  responsibility out and add the change to the smaller part. Cutting comments or squeezing prose
  leaves it as full as it was, minus its explanations. The limit is no reason to drop the change
  or to raise the limit. Choose the seam by what belongs together, not by which file has room.
- **Say when the task itself is wrong.** A workaround built on a wrong premise passes its
  checks and does the wrong thing.
- **Leave no scaffolding.** Remove the scratch files you made to iterate.
