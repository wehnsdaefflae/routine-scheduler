# Designs not yet built

Specs for work that is **decided but unbuilt**. Each entry states the problem from real
evidence, the shape, and the FIRST increment — enough that whoever picks it up is not
re-deriving it. An entry is deleted the moment it ships (its narration moves to the
subsystem doc it belongs to); an entry that stops being wanted is deleted too. Nothing here
describes current behaviour, so nothing here is a reference for how the system works today.

**Who builds from this file.** The `scheduler-builder` routine reads every `## ` heading here at
orient as one of the sources of its queue and deletes the entry in the commit that ships it.
`self-audit`, which keeps the item ledger, gives each entry an `in_progress` decision row whose
detail names this file as where it was decided, so the Items page can see it. Adding an entry
here is therefore an order, not a note: write one only for work that is actually decided, and
delete one the moment it stops being wanted. An OPEN QUESTION never goes here — only the builder
reads this file, so a "Decide: …" entry reached nobody who could answer it (five sat here from
2026-10-01 to 2026-11-05); ask it as a self-audit `D` row, which reaches the Decisions page, and
write the entry once it is answered (`tests/test_policy.py` refuses a question heading).
From 2026-08-26 to 2026-09-22 this file had no reader at all: five entries accumulated and
none was built, the oldest waiting thirty-three days through roughly a hundred and eighty
releases, because the builder's queue could not see it.

Started 2026-08-26 against 0.230.x, on the operator's order to clear the queued design
backlog. An entry headed by an item id answers that Messages-page finding; an entry
decided in conversation before any finding exists says so and carries none.

---

The five entries below were decided in the 1.0 rework session on the operator's order to hand
bounded tooling work to the builder; none carries a finding id. For each of them: the source tree
was reorganized into layered packages in 0.775.0 to 0.779.0 (`tests/test_layers.py` `LAYERS`,
`docs/architecture.md`), so a path in a recipe, a memory note or `.codemap/` that predates it is
stale; regenerate the map and trust the tree. The rework is still in flight in `src/rsched/web/`,
`src/rsched/engine/actions/`, `static/` and across `docs/`: edit there only what the entry itself
names. Hold every line written to CLAUDE.md § Standards (what, invariant, one-line why; no dates,
run ids or history in source; a test docstring is one paragraph; a module is never split to pay
a size ratchet). One entry is one release.

## The merge takes only a gate stamp that covers the candidate it merges

**Problem.** `deploy/merge-to-main.py` decides a candidate is gated from evidence that does not
identify it. `gate_verdict` accepts any green or flaky stamp whatever its mode, so a `quality`
stamp (ten seconds, no test run) qualifies a release merge. "Covered" compares the result file's
modification time with the commit time: the stamp records no commit, and a tree that was dirty
when it was gated passes. Nothing records which copy of the gate produced a stamp (the repo's
`deploy/gate/candidate_gate.py` or a routine's private copy). `gate_progress` raises on a ledger
row that was cut off mid-write.

**Shape.** A stamp's result records the head commit it gated, whether the tree was clean, its
mode, and the path and content hash of the gate script that ran. The merge accepts a stamp only
when its commit is the candidate's head, or every commit since is in a class that owes nothing,
by the classification the merge already computes; when its mode is at least the tier that class
owes; and when its tree was clean. A refusal names which of the three failed. A torn last ledger
row is skipped, never raised.

**First increment.** The commit, cleanliness and mode in the result file and the refusal in
`merge`, with tests beside `tests/test_candidate_gate.py` and the merge's own. The command lines,
exit codes, verdict words and stamp id format do not change: deploy scripts and two routines read
them.

## Every module imports alone

**Problem.** A module that only imports after another one has been imported is a cycle waiting
for the first process that starts differently. Two were introduced while packages were reworked
(a renderer reaching the run loop through the child-run package; an outcome module and an assist
predicate importing each other) and both were found by a one-off script, never by the suite. The
daemon met the same class at a restart: its shutdown path imports the restart assist late, after
new code was on disk.

**Shape.** One test imports every module under `src/rsched/` in a fresh interpreter of its own
and fails naming the module and the import chain. It has to stay inside the fast suite's duration
floor (`docs/testing.md`), so batch it: a few subprocesses, each forking one child per module.
The run-gate kit under `scheduling/gates/kit/` imports `kit_common` as a top-level name because
it runs as scripts inside the jail; either make that importable as a package member too or
exclude those files with the reason in the test.

**First increment.** The test, with whatever it finds fixed in the same release.

## The engine process imports only what a run needs

**Problem.** `python -m rsched.cli engine-run` is how the daemon starts every run and every
child. Importing `rsched.cli` now imports every subcommand's module, about 220 modules and 2 MB
more than a run uses, paid at each start.

**Shape.** The parser names every subcommand without importing its implementation; a
subcommand's module is imported when that subcommand is the one chosen. The console script
`rsched = "rsched.cli:main"`, `python -m rsched.cli engine-run`, the `--help` output and every
exit code stay as they are.

**First increment.** The lazy table, and a test that a fresh interpreter taking the `engine-run`
path has imported neither `rsched.web` nor a subcommand module other than its own. State the
measured difference (`python -X importtime`) in the commit message.

## Converged migrations are deleted before their markers expire

**Problem.** Two `MIGRATION(expires=…)` markers run out in January 2027, in the observation
renderer for memory kinds (`engine/observations/`, 2027-01-08) and in the cost read model's
accounting check (`readmodels/costs/accounting.py`, 2027-01-15); the health stream already files
`migration_due_soon` for both. On the day, every release gate on this host reds.

**Shape.** For each: establish from the live data under the routines home that nothing still
needs the migration (count what it would still convert, and say the count in the commit message);
then delete the migration code, its marker, its tests and any key that existed only for it. If
something has not converged, converge it in the same release and then delete.

**First increment.** Both, one release.

## A backup attempt killed while the off-box session prepares still leaves a row

**Problem.** `deploy/backup.sh` records each attempt so a killed night is told apart from one
that never ran. Two signal races in that record were closed in 0.779.0. A third remains:
`mirror_offbox_ssh` stamps the far end before it sets its in-flight marker, so a kill between the
two leaves no row. Separately, a backup test leaves its `rsched-offbox-test-*` directories behind
in `/dev/shm`; more than a hundred had collected on one machine.

**Shape.** The marker is set before the far-end stamp, as the local tier now does it, pinned by
a test that fails on the old order in the manner of the two existing race tests. The test that
creates the off-box directories removes them, also when it fails.

**First increment.** Both, one release. The script is production: prove the new order with the
test, and change nothing else in it.
