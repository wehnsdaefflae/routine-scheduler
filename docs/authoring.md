# Authoring library building blocks

Everything routines are built from lives in **one git-backed library** (Library tab):
workflow **patterns**, **rules**, **permissions**, **playbooks**, and **utils**. This
guide shows how to write each one, with a working example per type. The general shape is
always the same: a small file with a machine-read header and a human-read body, linted on
save, versioned in the library repo.

## Utils — how routines run code

A util is a **self-contained PEP 723 Python script** (`utils/<name>/main.py` in the
library) that any routine can call with `util name=<name> args=[…]` — and that you can run
yourself as `gu <name> …`. The util catalog *is* a routine's toolbox. (The one thing that runs
outside it is the `shell` action — the escape hatch, granted to few routines, meant for the
command you run ONCE. Anything a routine runs twice belongs here, as a util.)

The **docstring header is the only machine-read surface** — the engine, the catalog, and
the Settings page all parse it:

```python
# /// script
# dependencies = []
# ///
"""dir-tree — list a directory tree to a bounded depth.

usage: gu dir-tree ROOT [--depth N] [--max N] [--json]
calls: (none)
secrets: (none)
tags: files, listing, meta
net: none
fs: roots

The routine-safe replacement for `ls`/`find`: prints each entry as an indented name…
"""
```

Line by line:

- **First line** — `<name> — one-line summary`. This is the catalog entry every routine
  sees in its prompt; make the summary earn its tokens.
- **`usage:`** — the exact CLI invocation, and a BLOCK when there is more than one: every
  non-blank line under the `usage:` line, up to the next header key, is part of it. A
  verb-dispatched util lists one line per verb there (the label may stand alone on the
  `usage:` line, with the forms underneath), and that whole block is what a routine is
  shown — by `util name=list args=["dir-tree"]`, by a util search hit, and by the
  observation of a failed call. A verb that lives only in the prose below the block is a
  verb your callers will guess at.
- **`calls:`** — sibling utils this one execs via `gu <name>`, comma-separated slugs
  (`(none)` otherwise — prose on this line is rejected, because the parser reads slugs and
  would silently ignore it). The sandbox resolves secrets and network need TRANSITIVELY
  across this graph — an undeclared sibling call means the callee's secrets never reach it.
- **`secrets:`** — the env vars it needs, e.g. `secrets: OPENROUTER_API_KEY`. The engine
  **rejects** a util whose code reads a credential env var it doesn't declare — declared
  secrets are what the Settings page can prompt for, and the ONLY store keys injected
  into the util's environment at run time. A trailing `?` marks one OPTIONAL: withheld
  without a prompt when the user has not granted it, because a degraded call beats a
  stalled run. Optionality is the CALLER's call — a `?` here wins over a required
  declaration in a util this one `calls:`, since only this util knows whether the code
  path reaching that sibling is taken (a scorer rightly requires its own key; a util that
  scores only under `--score` marks it optional and runs prompt-free otherwise). Between
  two siblings the strict rule stands: one required declaration makes the name required.
  An `@verb` suffix binds a name to ONE VERB (`secrets: RSCHED_MACHINES,
  DEEPL_API@credentials`): it is injected only while that verb runs, so a verb-dispatched
  util's credential surface stops being the union of all its verbs' needs — without it,
  folding a credentialed sibling in would hand its key to every caller of every other verb.
  Repeat the name to bind two verbs (`K@a, K@b`); combine with `?` either way round. The verb
  vocabulary is **your own `usage:` block** — the engine reads the invocation table you wrote
  rather than your dispatcher, so a binding to a verb the block does not list is rejected when
  you save the util. The running verb is argv's FIRST token and nothing else, so a util whose
  default call leads with a URL or a pattern names no verb: every bound name is then withheld,
  and the observation says which, so a withholding never reads as a missing credential.
- **`tags:`** — required; the catalog groups and filters on them.
- **`net:`** — required: `outbound` (opens network connections) or `none`. Utils run in a
  filesystem/network sandbox (see [sandboxing](sandboxing.md)); a `none` (or undeclared)
  util gets no TCP at all.

The environment a util is given, beyond its declared secrets: `PATH` carries the library
root (so `gu <sibling>` resolves), `GLOBAL_UTILS_HOME` names that library, and
`RSCHED_UTIL_TIMEOUT_S` is the deadline THIS call has. Read that last one when the util
waits on something slow (an SSH read, a long HTTP poll) and set your own internal timeout
inside it: a util that owns its clock reports what it captured, while one that outlives the
deadline is terminated with its process group (SIGTERM, then SIGKILL 30 s later for whatever
ignores it) and keeps only what it had printed. An abort of the run ends a util the same way at
once (exit 130), so state worth saving is saved in a SIGTERM handler, which gets that grace.
Per-routine scripts get the same three.

Two gates run before a util reaches the library:

1. `header_problems` — the docstring standard above (missing `tags:`/`net:`, undeclared
   secrets). The `gu` dispatcher enforces the same declarations from the library side
   (`gu lint <util>`), because it is what reads them when a util actually runs; it is tracked
   as `util-seed/gu` with `tests/test_dispatcher_seed.py` pinning those verdicts (D225). It can
   import nothing, so it carries its own copy of the header parser, and
   `tests/test_dispatcher_header.py` holds that copy equal to the engine's over generated headers.
2. `--selftest` — every util must implement a **fully offline** selftest; the engine runs
   it before saving. A util that can't prove itself in a sandbox doesn't land.

The selftest runs on the candidate **out of the live path** (F584/D161, `rsched/execution/utils_stage.py`):
the script is staged inside the library under a throwaway `staging--<name>-<pid>-<token>` slug,
selftested there, and written to `utils/<name>` only if it passes. So no routine's `gu <name>`
can ever reach an untested script — not during the 120 s selftest, not during the dependency
prewarm ahead of it — and a failure needs no rollback, because the library was never changed: a
revision keeps serving its working script, a creation never appears. A staged candidate is
hidden from `gu list` and the catalog, and the `staging--` prefix is refused as a util name.
Staging happens INSIDE the library on purpose: a selftest may call siblings via `gu`, and its
secrets, `net:`, `fs:` and verb scope come from its own header read at that library — in a
library of its own a good util would fail for want of a sibling. The one cost is that uv builds
the candidate's PEP 723 environment afresh per attempt (in the prewarm phase, outside the
selftest's timed window).

Whether a routine may write utils at all is its `write_util` capability; the approval
level (`always` / `creations` / `never`) decides when you're asked first. A run proposes,
you approve on the Decisions page, the selftest passes, the util is committed — and is
immediately available to every other routine. One rule sits above all of that: a util the
user **deleted** from the library is never recreated silently — the engine rejects the
write and has the routine ask first ([sandboxing](sandboxing.md) § never recreate).

## Workflow patterns — control flow as a Python file

A pattern (`workflows/<slug>.py`) **depicts** a routine's control flow; it is *never
executed*. It's parsed statically and, at routine creation, `decompose` turns it into the
routine's own `main.md` + `stages/` markdown. Python is the notation because branches,
loops, and error handling read better as code than as prose.

The required pieces (see `general-task.py` in the library for the full example):

```python
"""General task — the sane default workflow.  (docstring = orientation for humans)"""

from routine.params import (
    DELIVERABLE,    # str       — the concrete artifact this routine produces
    SOURCES,        # list[str] — the inputs each run draws from
)

META = {
    "name": "General task",
    "slug": "general-task",
    "description": "The sane default — orient, do the work in verified steps, record, commit.",
    "when_to_use": "Most recurring instructions with no more specific pattern…",
    "version": 15,   # bumped whenever the instructions change; a routine records the one it was built from
    "tags": ["general", "research", "tool-use"],
    "includes": ["ask-policy", "web-research", "decision-record"],  # general rules it presumes
    "tools": None,   # or a list restricting action kinds ("finish" is always allowed)
}

PHASES = ["bootstrap", "steady", "wrap-up"]       # the cross-run progression

def main():
    """One run — the top-level control flow, one function per step below."""
```

Rules of the form:

- **`from routine.params import …`** — dummy imports that *name the parameters* the
  clarifier must pin down for a concrete task (type + meaning in the trailing comment).
  They resolve to nothing; they are the pattern's parameter contract.
- **`META`** must be a literal dict; `tools:` restricts which action kinds materialized
  routines may use. It must COVER the pattern's `from routine.actions import` line:
  `kindsurface.effective_kinds` narrows the schema to `tools:`, so a kind the pattern
  imports but the allowlist excludes is prose describing a channel the run cannot
  emit. `lint/workflows.py` fails on the disagreement.
- **`PHASES`** is a literal naming the cross-run progression (the UI's phase graph
  itself comes from the materialized routine's stage modules — the engine tracks the run's
  live position from its stage-module reads; CLAUDE.md "Phase, stage, state" holds the rule). Record it under the `phase` key of
  `state/phase.json`: that is what the composer reads; a routine that invents its own key
  writes a file matching nothing. The phase is a LIFECYCLE value set at a milestone (bootstrap
  → steady, building → waiting), never a per-stage cursor: the engine already marks the stage
  a run is in when it reads `stages/<name>.md`. A pattern imports `from routine.state import
  phase` only when PHASES has more than one entry, and imports nothing else from there — see
  "A contract names only the task" below.
- **`DONE_WHEN`** is a literal naming what ONE finished run of this kind leaves behind, one
  `"d<n> · <step> — <outcome>"` line each. It is the skeleton decomposition turns into the
  routine's own `## Done when`, filled with THIS task's words (and the person's own, when
  creation collected them); every main finish accounts for each line (`library/donewhen.py`,
  `engine/finish/accounting.py`). Write outcomes the run's transcript can show, never "at least N",
  never a cap phrased as a quota, never a prohibition, and so that each line can honestly be
  "not due" on a run where it does not apply. Every line is a TASK outcome — never the run's
  own record (below). A harness (`meta` tag) carries none. A
  materialized routine's `## Done when` must also carry at least one line NAMING a measure of its
  OUTCOME contract by id (`outcome:` in routine.yaml, docs/rules-permissions.md "The outcome
  row") — a recipe of process lines only can be met in full by a run that produced nothing for
  its principal, and `rsched validate` fails it.
- **`CHECKS`** (optional) is a list of the stage exit checks a routine built from the pattern is
  BORN with (`lint/workflows.py`): `{"path": "state/gate.json", "check":
  "written_this_run"}`, or a `state` check with its `key` (and `equals`, `binding`). Each path is
  pinned through decomposition, and each check lands in the `outputs:` frontmatter of the
  generated stage whose outline says it PRODUCES that path; a check no stage claims is left out
  rather than guessed onto one. Only paths every routine of the kind writes belong here — a
  pattern's other files are named per task. `script` checks are refused: a routine has no
  scripts of its own at birth. `rsched lint` judges the literal.
- There is deliberately **no end-of-routine literal**. Whether a ROUTINE ever finishes for good
  is its operator's FINISH LINE (`state/finish-line.json`, `runs/finishline.py`), set on the
  routine page or proposed at creation — never a pattern's claim. A pattern for a job with an
  end says so in its `when_to_use`, since that is what the creation flow ranks on.
- One top-level `main()` whose body is the per-run control flow; one function per step.

`lint/workflows.py` gates every save (the Library editor shows the findings inline). A new
pattern is also drafted when the person picks `generate` while creating a routine — it lands in
the same library, subject to the same lint; no run drafts one on its own initiative.

## A contract names only the task

A pattern's `DONE_WHEN`, a recipe's `## Done when` and the steps both describe are the routine's
CONTRACT: every finish accounts for each Done-when line, so a line about the run's own record
buys bookkeeping on every run and delivers nothing to anyone. The run's PROCESS RECORD is the
engine's — it files each run's account from the finish summary into LEDGER.md (no run writes or
rotates it), marks the stage a run is in when it reads a stage module, and files the free `note`
side field — so a contract that also asks the run for it asks twice. Measured 2026-11-06 over 24
routines' last runs: twelve spent more turns orienting on and recording themselves than on their
task, and about 60% of the fleet's Done-when lines named a record. Hence:

- no step whose job is recording the run — no record/log step, no ledger write or rotation, no
  phase write between stages, no orient step that reads the whole ledger (the state digest
  carries what the last run left);
- a `state/` file holds the PRODUCT, or a cross-run cursor the TASK needs (what was already seen,
  the lifecycle phase); a state update repeated the same way every run is a `script` call;
- every Done-when line names what the WORK produced or established — never a LEDGER entry, a
  state/phase/memory/notes write, a cursor advance as such, or what the finish summary must
  contain. The routine's outcome-contract line (`authoring/outcome_contract.done_when_line`, the one
  naming `scripts/outcome.py`) is the task by definition.

The CAUSE is the generator, so the rule is stated first in its two prompts
(`taskcontract.PATTERN_CONTRACT` in `draft.FORMAT_SPEC`, `taskcontract.RECIPE_CONTRACT` in
`decompose_prompts.SELF_CONTAINED`, which rides the main call and every stage call). Unlike the
util-name rule below, its defects have a FIXED vocabulary — the run's ledger by its capitalised
name or as a "ledger entry", the work log, `phase.json`, `.memory/` and notes, the finish summary
or report, a cursor — so a machine check backs it at every gate (`library/taskcontract.py`):

- `lint/workflows.py` fails a library pattern that imports `ledger`, tells a run to write or
  rotate the ledger, or has a DONE_WHEN line naming the run's record in ANY clause (a pattern is
  the skeleton every recipe starts from);
- the materialization pipeline refuses a generated main whose Done-when line is about NOTHING
  but the run's record, or a main or stage telling the run to write the ledger — an invalid
  payload, retried like a malformed one;
- `rsched validate` prints both as `FAIL  recipe ·` rows that turn the command red, and a
  Done-when line that names a record in only SOME clause as a `NOTE  recipe ·` row (it still
  names a task outcome, and may carry the person's own words).

The vocabulary deliberately leaves out `state/` files and a lower-case "the ledger": a watchlist,
a manifest or an evaluation ledger's rows are PRODUCT, and no word list can tell them from
bookkeeping — a false positive there is what would get the check switched off.

## No named utils — a recipe says WHAT, never which tool

A workflow pattern, a materialized recipe (`main.md` + `stages/`), a rule and a playbook all
describe the WORK. None of them may name a util or show a util's flags. They name the CAPABILITY
a step needs — "fetch the page", "run the repo's test suite", "publish the site" — and the run
picks the tool: it is shown the whole util catalog in its CAPABILITIES prompt section (NAMES
ONLY since 2026-11-14, grouped by category and derived live from disk, so it can never be
stale), finds the one for a need with the `util` action's `search` verb, and gets any single
util's one-line summary and exact `usage:` block — every invocation form it lists, not only the
first — for one cheap turn via the `util` action with name `list`. Which util worked,
and with which arguments, is then persisted in the ROUTINE'S OWN memory/notes — that, not the
recipe, is where tool knowledge accumulates across runs. A tool named in a recipe goes stale the
day it is renamed or removed, and it pre-empts the discovery that would have found a better one.
There is no exemption for meta or maintenance routines.

The generation prompts (`authoring/decompose_prompts.py` and `authoring/draft.py`) state
this order where prose is written. `lint/toolnames.tool_names` also checks explicit call
forms, not a dynamic catalog of tool words: implementation calls FAIL library lint, while live
recipes receive a NOTE. Its remedy is to rewrite the step around the capability, retaining
service/protocol names, and let the run discover the tool from its live catalog.

**And a recipe WRITE is refused on it** (`engine/files/recipeprose.py`), which is what makes the
order enforced rather than merely written: a `write_file` or `edit_file` landing on `main.md`
or a `stages/*.md` runs the same check and returns the refusal as the write's own error,
naming the tool it saw and the wording to use instead — on the turn that made it, where it is
free to fix. Only a NEW call form is refused: an edit to a recipe that already breaches the
order goes through untouched, because refusing the repair would be worse than the breach, and
a defect in the checker itself can never block a write. The reason that gate exists is
measurable — the order had been in the rule library and in this guide for weeks while live
recipes kept breaching it, since nothing in any write path read the finished document back.

Three things a recipe may legitimately name, whoever is writing it:

- The SERVICE or PROTOCOL the work touches — "the newsletters in the Gmail inbox", "published
  over FTP", "post to the Discord channel". A util that shares that name is a coincidence; what
  is forbidden is an invocation (`gu <name>`, `util name=<name>`, "the `<name>` util", flags).
- A PATH named after the tool that writes it (`<repo>/.codemap/`,
  `.control/health-events.jsonl`) — a task fact the recipe must state exactly.
- A LIBRARY SUBJECT: the catalog entry being reviewed/retired/consolidated, a verdict naming
  its subject, or an export/sync/inspect operation targeting the scheduler-library repository.
  The call-form linter recognizes explicit subject forms from `global-utils-review` and
  `library-sync`, not those routine names. Unrelated implementation calls in the same prose
  remain findings; arbitrary tooling instructions gain no exemption.

`state/` and `.memory/` are outside the rule entirely: naming the tool that worked is exactly
what a routine's memory is for.

## Rules — the general rules routines follow

A rule (`rules/<slug>.md` in the library) is principle prose — *how* to work, never *what*
task to do:

```markdown
---
effect:
  with: appends what it changed, chose and rejected where the next run reads it first
  without: leaves only artefacts; the next run re-buys old lessons
  when: a routine that works one problem across runs
tags: [self-management, record-keeping, review]
---
# rule: decision-record — keep the reasoning the artefacts cannot carry

Read the record before you explore. Append one entry per run: what changed, why, and the
candidates you rejected with the reason…
```

The linter enforces the shape: the `effect:` block (`with` / `without` / `when` — what holding
the rule changes, which is what the routine page labels its control with, and the `when` line the
state digest shows beside the held slug), three tags at the minimum, the heading form
`# rule: <slug> — <summary>`, and **no** `requires:` (a rule grants nothing). A rule may declare
`expects:` (an entity its prose presumes) and `assists:` (its operative line, surfaced at the
moment it applies — [rule assists](rule-assists.md)).

A rule is GENERAL by construction and has exactly ONE copy. Routines hold slugs
(`routine.yaml` `rules:`), read the prose on demand with `read_rule`, and apply it to their
own case — so revising the library text reaches every holder at its next run, with no
migration and no per-routine fork to drift. That leverage is also the hazard: write for the
routines you did not have in mind. A rule that needs to name a util, a routine or a file has
stopped being general — that mechanism belongs in a recipe or a permission doc.

Two owners, deliberately split. WHICH rules bind a routine is config, so only the user
changes it (the routine page's *General rules* panel). The TEXT is the library's: the user
edits it on the Library tab, and a routine holding the **rule-authoring** permission may
`write_rule` — under its own approval dial (`rule_confirm`), because a revision lands on every
holder. Deletion is nobody's action: it would silently un-bind every holder, so a rule that
should go is reported and the user removes it.

## Permissions — conduct docs over enforced capabilities

A permission (`permissions/<slug>.md`) is the *conduct* half of the two-layer permission
model; the enforced half is the routine's `capabilities:` mapping. The frontmatter's
`requires:` names what the doc presumes, which drives the UI cascades:

```markdown
---
effect:
  with: posts to Discord through the bot — by default to your agent channel
  without: reads the channel wherever the bot secret is granted, but never posts
  when: it has something you want pushed to your phone
tags: [communication, messaging, outbound]
requires:
  utils: [discord:send]     # a whole util, or ONE verb of it
---
# permission: messaging-discord — post to Discord through the bot

The default channel is the operator's agent channel: a post there is a notice, never a
decision surface — a decision goes through `ask_user`…
```

The body is the doc's whole contribution to a holder's prompt, cut on a line boundary past
1,000 characters (`engine/prompt/capabilities.PERMISSION_NOTE_MAX_CHARS`), so write the conduct first
and keep it short. `effect:` is required as on a rule. `requires:` may name only `actions` and
`utils` — never a setting (`confirm`, `runs`, `reminders`: those are the user's choice per
routine, not a doc's demand).

## Playbooks — reusable conversation briefs

A playbook (`playbooks/<slug>/MAIN.md` + optional detail files) seeds a **conversation**
with a proven brief — the save-instruction / use-instruction pattern. Front matter is
`slug / title / when / tags / axis / updated` (`axis` = what varies between uses); the
body is `## Parameters` (with `{{named}}` placeholders) + `## Instructions`. You rarely
write one from scratch: finish a conversation that went well and click **Save as
playbook** — the system distils it from the transcript. See the [Playbooks](playbooks.md)
guide.

See also: [Getting started](getting-started.md) · [Rules & permissions](rules-permissions.md) · [Playbooks](playbooks.md)

## A new routine's settings

A new routine's settings are written into its own `routine.yaml` in full, so the file says what the routine is from its first line; settings patterns ([patterns](patterns.md)) replace templates and domains' shared config as the library's named starting points.
