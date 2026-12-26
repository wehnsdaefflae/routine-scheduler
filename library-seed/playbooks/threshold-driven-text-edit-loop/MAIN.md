---
slug: threshold-driven-text-edit-loop
title: Raise one document's evaluator score past a threshold without breaking its other constraints
when: 'One document must cross a numeric threshold on a scoring model or rubric, while its word limits, its other passing scores and its factual accuracy hold.'
tags:
- evaluation
- measurement
- text-editing
- documents
- iteration
axis: which DOCUMENT, target metric and threshold, which constraints must hold and how the files are laid out vary — the loop of staged candidates under a frozen evaluator, the check that ties each score to the text it measured, and the guarded publication stay fixed
updated: '2026-12-26'
setup:
  permissions: []
  rules:
  - evidence-discipline
  - change-scope
  - verify-independently
  workdir: '{{workspace}}'
  fs_write_roots:
  - '{{workspace}}'
  fs_read_roots: []
  connections: {}
  note: >-
    Grant WRITE on `{{workspace}}`, which holds the document, its baseline, the candidates and the
    evidence. The evaluator is a configured capability with a credential of its own in the central
    store: without it there is nothing to measure against, so settle that access before the first
    edit. Every measurement is a paid call; say what the search may cost.
---

## Parameters

- `{{document}}` — the one text to improve. Every sibling of it stays untouched.
- `{{target_metric}}` — the metric to raise (the probability of one label, one rubric score).
- `{{threshold}}` — the pass condition, stated strictly ("> 0.80").
- `{{baseline_value}}` — the current measured value of `{{target_metric}}`.
- `{{frozen_evaluator}}` — the exact test: model, prompt and definitions, the fields it reads,
  the option strings. It must not change.
- `{{preserve_constraints}}` — what must not regress: a range of words, other scores that already
  pass, factual correctness.
- `{{workspace}}` — the root for the baseline, the candidates, the evidence and the published
  files.

## Instructions

1. **Scope hard.** Work only on `{{document}}` and only on `{{target_metric}}`. Leave its siblings
   alone, reopen no audit the user did not ask about, and never report unrelated work as done.
2. **Read the saved method notes first.** Failure modes known from earlier passes, such as a
   contaminated candidate folder or an altered evaluator wording, are avoided, not rediscovered.
3. **Freeze the evaluator.** Rebuild `{{frozen_evaluator}}` from the raw request the last audit
   recorded. Never tune a definition, a prompt or an option string to move the score: that
   invalidates the result.
4. **Rebuild a clean baseline.** Extract the current `{{document}}` into a fresh folder, build its
   evaluator input and measure it once. Confirm that it reproduces `{{baseline_value}}`; where it
   does not, resolve the discrepancy before you edit.
5. **Write a staging helper.** It generates each candidate from the untouched baseline by explicit
   text replacements, never from an earlier candidate. Give it a selftest, and a guard that
   rejects a candidate that breaks `{{preserve_constraints}}` before the file is created.
6. **Test one hypothesis at a time.** Each candidate is small, motivated by what the target metric
   is about (name the concrete mechanism), and neutral in length where possible. Measure it under
   `{{frozen_evaluator}}`. Apply nothing to `{{document}}` yet.
7. **Verify the evidence that was actually sent.** Before you trust a passing score, compare the
   request with the staged file, down to whitespace and joined words. Discard a result whose input
   does not exactly describe the candidate, even if it passed, and measure the corrected input.
8. **Gate on the other constraints too.** Check `{{preserve_constraints}}` for every promising
   candidate, on the changed fields and on the whole text. Drop one that passes
   `{{target_metric}}` and regresses something else.
9. **Prefer an edit that is also right.** Keep the correction of a claim known to be false even
   when it does nothing for the score, and measure the combined version instead of shipping one
   you know is wrong.
10. **Stop at the first verified pass.** Never repeat a failed measurement to fish for a better
    draw, and do not optimize past `{{threshold}}`.
11. **Seal before you publish.** Write a checker, with a selftest that rejects mistyped evidence,
    that ties the exact published text to the exact recorded measurement.
12. **Publish guarded.** Update only `{{document}}` and the overview that summarizes it: refresh
    the scores, remove times inherited from the earlier audit from fields measured anew, keep the
    earlier audit, and leave the remaining failures annotated. Then read back and compare the
    published text, the scores, the constraints and the unchanged siblings.
13. **Correct stale records of state.** Bring the plan and phase files in line with the verified
    result. Close only the goal the user asked for; leave separate unfinished requirements open.
14. **Report precisely:** the new value against `{{baseline_value}}`, which fields changed and why,
    the checks passed, the remaining failures with their numbers, the files updated, the margin
    where it is thin, what the metric does not mean, and that nothing was submitted anywhere.

## Notes

- A score moved by changing the evaluator is not a result; neither is one whose input had a typo.
- Editing an edited candidate is the most common silent error: regenerate from the baseline.
- Expect many near misses. Log each candidate's value and verdict, so the search can be audited.
