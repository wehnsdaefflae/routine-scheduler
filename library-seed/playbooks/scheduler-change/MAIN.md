---
slug: scheduler-change
title: Change the scheduler itself — diagnose, build, gate, merge and restart
when: Something in this scheduler is wrong or missing — a page that confuses you, a card you cannot act on, an engine check that lets a bad proposal through — and you want it fixed and live, not filed.
tags:
- code
- scheduler
- release
- deploy
- sandbox
axis: the PROBLEM you bring varies; what stays fixed is this repo's loop — reach to the tree and the gate proven before a verdict is promised, evidence from the live instance first, one worktree per change, red-first tests, one gate of record, the one merge path, and a restart you approve
updated: '2026-12-26'
setup:
  permissions:
  - shell
  rules:
  - fix-the-cause
  - change-scope
  - git-checkpoint
  - verify-independently
  - evidence-discipline
  - make-failure-visible
  - ask-policy
  - outcome-first
  - problem-routing
  - web-research
  workdir: '{{checkout}}'
  fs_write_roots:
  - '{{checkout}}'
  - ~/routines/.control
  fs_read_roots:
  - ~/routines
  - ~/conversations
  - ~/.local/share/routine-scheduler-libraries
  connections: {}
  note: >-
    This is the scheduler's own source, and the conversation can change it, gate it, merge it to
    main, push it and restart the daemon that runs it. Shell is what makes that possible.
    `{{checkout}}` is the workdir and a write root. ~/routines/.control is writable because it
    holds the restart sentinel. It is the daemon's control folder, so untick it if you will
    restart by hand. Every routine's files are READ-only, for diagnosing from real records. The
    roots named here are the default homes; change them where this instance keeps its homes
    elsewhere. Nothing here can write a routine's config. The conversation asks you before it
    merges and again before it restarts.
---

## Parameters

- `{{problem}}` — what is wrong or missing, in your words: what you saw, where, and what you
  expected instead. A screenshot's description or a card's text is enough.
- `{{evidence}}` — where you saw it, if you know: a qid, a run id, a routine's slug or a page
  of the console. Default: the conversation finds it from `{{problem}}`.
- `{{scope}}` — optional: what NOT to touch, or "only the UI" / "only the engine".
- `{{checkout}}` — absolute path of the scheduler's source checkout, the one the daemon runs
  from.

## Instructions

0. **Prove your reach before promising anything.** The setup can have been skipped or trimmed. In
   the first reply, read a file in `{{checkout}}` and run `python3
   deploy/gate/candidate_gate.py --help` from it. If either is denied, say so at once, name what
   you can still do (diagnose, write code through the granted paths) and agree who runs the gate.
   Spend no turns on workarounds; `sandbox-and-gate-reach` says what each wall means.
1. **Find the problem in the live instance before reading code.** Start from `{{evidence}}` and
   locate the records behind `{{problem}}`: the pending card under
   `~/routines/<slug>/questions/`, the run's transcript, the reports ledger in
   `~/routines/.control/`. Quote what they actually say. Then say
   what causes it. Usually there is a cause under the symptom: a card asking you to decline
   another is a symptom; a run with no way to withdraw a card is the cause. Name both, and
   say which one you will fix.
2. **Measure how often it happens.** Count the same pattern across every routine's records, so
   the fix is sized to the problem and the CHANGELOG can say what it ended. Prefer a replay
   over a guess: run the new check over the live records and report what it would have
   refused and what it lets through.
3. **Read `CLAUDE.md` and the one `docs/` page for the subsystem**, then only the modules it
   names. Note every ceiling the change will meet: the file-size cap and its ratchet
   (`tests/policy/size_ratchet.json`), the prompt budget (`tests/engine/prompt/prompt_budget.json`), CLAUDE.md's
   own line cap, and the static export ratchet. A file at its ceiling needs the change paid for
   in the same file, or an extraction first.
4. **Work in a worktree, never on main.** `git worktree add -b audit/<short-name>
   .audit-wt/<short-name> main` from `{{checkout}}`, and make every edit there. The main
   checkout is shared with every other writer of this repo, the routines that maintain it
   included; leaving it dirty blocks their merges.
5. **Make the smallest change that fixes the cause**, within `{{scope}}` and in the conventions
   of the file you edit.
   Sweep the prose with it: docstrings, `docs/`, `docs/prompt-anatomy.md` for any string the
   model sees, CLAUDE.md for a new contract (one line), and a CHANGELOG entry under a bumped
   minor version in `src/rsched/__init__.py`.
6. **Pin it with a test that fails first.** Engine and web behaviour get a fast test, and
   anything a person sees on a page gets a browser test under `tests/ui/`. Run a selection
   through the release gate, which takes the shared gate lock for you (two concurrent gates
   run the box out of memory), from the main checkout: `python3
   deploy/gate/candidate_gate.py <worktree> tests --lock-wait 1500 -m "" <test files>`. Neuter
   the fix once and watch the new test go red before you trust its green, and read `test-traps`
   first: a test that went red this way can still pin the bug's own behaviour.
7. **Run the strict gates on the whole tree:** `candidate_gate.py <worktree> quality` (ruff,
   mypy, the dead-code and size ratchets). Fix what they find; never add an ignore without its
   reason, and never raise a ratchet to make room.
8. **Commit in the worktree, then get ONE gate of record on it:**
   `candidate_gate.py <worktree> release --detach --lock-wait 1500` prints a stamp; poll it
   with `status --stamp <stamp> --wait 1500` until it answers. Green or flaky means every stage
   ran. Red means restore the tree and fix it, never merge. A `timeout`, `unavailable` or
   `invocation_error` is no verdict, neither a red nor a pass: say so and do not merge on it. When
   the operator ran the gate on the host, their stamp is the verdict of record and your own
   attempts are discarded.
9. **Ask before landing.** Show what changed, what the gate proved, and what is still unproven,
   any defect someone else found in your fix included. Then ask ONE question with `ask_user`:
   merge to main? On yes, run `deploy/merge-to-main.py plan`, then `merge --branch audit/<short-name> --tree
   .audit-wt/<short-name> --gate-stamp <stamp>`. It rebases, numbers the version and pushes.
10. **Ask before restarting.** The daemon serves the old code until it restarts. On yes, write
    `~/routines/.control/restart.request`. The daemon exits at its next quiet gap and never
    kills a run. Confirm that `/api/status` reports the new version and commit, and
    `build_skew` false.
11. **Tear down:** remove the worktree and delete the branch once main carries it.
12. **Report the outcome and what it did not cover:** what landed, which stamp proved it, what
    the replay showed, which attempts were dead ends, and anything you found and left alone. If you
    left something, give it as a next step rather than a hidden gap.

## Detailed references

In this playbook's folder of the library, `playbooks/scheduler-change/`:

- `sandbox-and-gate-reach` — what to do when the gate, the worktree or a background task is walled
  off, and how to read the gate's verdict words.
- `test-traps` — the test policy that turns a gate red late, and the defects a neutered fix does not
  expose.

## Notes

- A decision about the operator's data or config is never made in code: a run proposes it,
  and a person accepts it on the Decisions page. If the fix needs a config change, file it as
  an `ask_user` with a `config_patch`.
- When an earlier card you filed turns out wrong, file the corrected one with `supersedes`
  naming it. Never ask the operator to decline a card. Say when a card you filed has
  become moot.
- `main` moves under you: other writers merge too. The merge script rebases and says what the
  rebase owes; when it refuses, re-gate on the rebased bytes rather than merging on an old
  verdict.
- Before calling anything overdue, check the clock on the record: run ids are always UTC, which need
  not be the operator's time. Probe before you claim that a capability is gone.
