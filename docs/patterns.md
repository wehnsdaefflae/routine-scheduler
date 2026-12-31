# Settings patterns

A routine's settings — its schedule and run gate, what it may do, which general rules it practises,
its budgets, roots, models and finish line — are mostly the settings of its kind of work. A
**settings pattern** is that kind written down once: a library document that routines of the kind
start from and are read against. The instruction stays the task alone; the pattern holds the rest.

A pattern is a reference, never a layer. The routine's own `routine.yaml` holds every value, and
nothing is resolved from the pattern at run time.

## What a pattern is

One YAML file per pattern, `<library>/patterns/<slug>.yaml`. `src/rsched/library/patterns.py` knows
the files; `src/rsched/settings/patterns.py` knows what a document may say.

```yaml
title: Watcher
summary: Checks its sources for what is new since the last run, verifies it and delivers …
workflow: watch-and-report        # the abstract workflow the pattern is designed around
when: The job is to keep an eye on sources … and report what is new
asks:                             # what creation must ask when the task does not answer it
  - field: run_gate
    question: Where does new material arrive — which mailbox and senders, which feed …?
settings:                         # the governed values (src/rsched/settings/fields.py)
  schedule: {friendly: {frequency: daily, time: "07:00"}}
  run_gate: {enabled: false, timeout_s: 30, checks: []}
  permissions: [util-authoring]
  capabilities: {actions: [revise_util, write_util], confirm: creations, reminders: local, …}
  rules: [ask-policy, audit-coverage, decision-record, evidence-discipline, …]
  reminders: []                   # curated reminders listed for this kind of work
  finish_line: {outcomes: [], until: ""}
  budgets: {max_turns: 100, max_wall_clock_min: 60, …}
  keep_runs: 30
  …
```

`title`, `summary`, `workflow` and at least one setting are required. `created` is stamped when the
pattern is written, and `from_routine` names the routine it was saved from.

A pattern is **immutable**: it is created, read and deleted, never edited, because an edit in place
would change what every follower is compared with without any of them changing. A routine that
should differ from its pattern differs in its own file; a new kind of work is a new pattern.

The library ships twelve, each built on one abstract workflow:

| pattern | workflow | for |
|---|---|---|
| `watcher` | `watch-and-report` | keeping an eye on sources and reporting what is new |
| `project-steward` | `steward-a-project` | a project over weeks: backlog, obligations, steered through asks |
| `personal-steward` | `steward-a-project` | a personal project steered through asks |
| `mailbox-service` | `answer-a-mailbox` | classifying and answering one mailbox |
| `daily-operator` | `run-daily-operations` | the day's outward operations, verified and logged |
| `code-maintainer` | `maintain-a-codebase` | sweeping, fixing and shipping a codebase |
| `instance-builder` | `maintain-a-codebase` | building the scheduler's own decided backlog |
| `instance-auditor` | `audit-and-propose` | measuring one side of the instance, handing decisions on |
| `library-curator` | `curate-a-library` | revising the shared library from how runs used it |
| `queue-worker` | `drain-a-work-queue` | draining a queue of files or items through a worker |
| `mirror-sync` | `sync-a-mirror` | keeping a copy in step with its source |
| `one-job` | `do-one-job` | one dated piece of work, then done |

The other shipped workflows have no settings pattern:

- `supervise-a-run` is one rung of the escalation ladder. No person and no run chooses it: the
  engine starts it when a routine's `ladder.enabled` is true and an escalation is due
  (`src/rsched/engine/oversight/ladder.py`).
- `converse` is a conversation's workflow, and a conversation follows no pattern.
- `curate-and-act`, `autoresearch-a-method` and `general-task` are workflows a routine may be built
  on. Such a routine is offered every pattern, and its workflow does not decide which one fits.

### What a pattern carries that is easy to miss

- **A run gate.** A pattern for work that often has nothing to do can carry the checks that tell
  ([run gates](run-gates.md)); its `asks` collect the specifics, such as which mailbox or feed.
- **Shared reminders.** `reminders` lists the curated reminders that belong to its kind of work
  (reach `listed`, [reminders](reminders.md)); a follower's `shared_reminders` holds them.
- **A finish line**, when the kind of work ends. It is usually empty with an `asks` entry, because
  the finish line is the routine's own.
- **All the rules a follower holds**, the default ones included: creation replaces the default list
  with the pattern's.
- **Whether routines of this kind are supervised.** `ladder` (on or off, and its `rung_height`),
  `ladder_turn_interval` and `oversight_turns` are governed settings like any other.
- **No opinion on models.** The shipped patterns leave `models` empty. An unset `uncensored` role
  takes the instance's `system_uncensored_model`; without one, creation fills the role from what the
  instance's other routines use (`src/rsched/authoring/uncensored_default.py`). A role a pattern
  does name is never replaced.

## A routine follows a pattern, and does not inherit from one

`routine.yaml` names it (`pattern: watcher`) and holds every value itself: they were copied in when
the routine was created, or accepted when it began to follow the pattern. The routine page reads the
routine against the pattern:

- An **override** is a governed field whose value differs from the pattern's (`fields.overrides`),
  and the page marks each one. A routine in a scheduled lane runs on the lane's clock, so its own
  schedule is not compared.
- **Never governed**: the name and description, which make one routine that routine, and the
  operator's own switches `chain_actions`, `root_check` and `isolation`. A trigger's id and webhook token are
  identity, so two routines that each hold a webhook trigger hold the same setting.

`GET /api/routines/{slug}/settings` returns the routine's values (`fields`), the field vocabulary
(`meta`), its pattern, the `overrides`, the pending changes (`draft`), an accept waiting for a run to
end (`held_accept`) and the patterns that already carry exactly these values (`identical`).

## Pending changes and the one accept

Nothing proposes a change by writing it. A proposal — from creation, from "Recommend for this
routine", or from following another pattern — is a **draft**: one document per routine,
`.control/settings-drafts/<slug>.json` (`src/rsched/settings/drafts.py`), with a proposed value and a
reason per field under one message. It lives outside the routine's own directory because a run can
write there, and could otherwise author its own grant and wait for a click.

The page shows each pending value in place against the saved one. The person keeps or drops each,
edits any other value, and presses one **accept changes** (`POST /api/routines/{slug}/settings` with
`{changes, base?, pattern?}`):

- The accept lands whole or not at all: the config fields, the triggers and the finish line are each
  checked before the first is written, and each goes through the writer that already owns it.
- A value the routine already holds is dropped, so an accept never commits a change that is none.
- An accept carries `base`, the values its page was read with. A field decided since — by hand on
  the routine's own page, by another surface, by a grant — makes the whole accept a 409 naming that
  field, because its absolute values would overwrite a newer decision. An accept without `base`
  asserts nothing and applies as before; the page sends one only when `accept_guards_base` says the
  serving process knows the field, since `static/` is read from disk while the process is whatever
  booted.
- The draft is cleared. `DELETE /api/routines/{slug}/settings/draft` discards it without applying.

**While a run is active** the accept is refused and held, because a live run keeps the configuration
it booted with. The settings page shows it waiting, with its changes and when the run is expected to
end, and it is applied through the same function when the run ends. A held accept **expires** if one
of its fields was changed while it waited. It is the same rule at both doors: an older click does not
overwrite a newer decision. The page then names the field that moved.

### A proposal the accept would refuse is never stored

`src/rsched/settings/validate.py` is the one judge. `drafts.write` asks it about every value, and an
invalid one raises an error naming the key and what was allowed (the settings routes answer 422).
The accept is whole-draft, so one bad value stored would take every other kept change down with it.
The same judge validates a pattern's values, which become a new routine's, and a stored draft is read
through it, so one bad row falls away and the rest can still be accepted.

A field is judged in one of three ways, and every governed field is in exactly one:

| where | how |
|---|---|
| `validate.semantic_checks()` | the shape against the accept's own patch model, then the meaning with the very function the accept runs |
| `validate.whole_field_checks()` | `finish_line` and `triggers` are not patch fields, so their owners judge the whole value |
| `validate.NO_SEMANTIC_CHECK` | the shape alone, each field with the reason nothing more can refuse it |

Machines, models, rules and shared reminders are checked against the instance's catalogs, and only
where the caller has them: a missing catalog is no evidence that a value is bad. The judge is never
stricter than the accept, since a stricter one would refuse a proposal that works.
`tests/settings/test_filing_validation.py` keeps the split complete and pins the refusals.

## Where patterns meet a routine

**Creation.** The preview of a `create_routine` draft lists the patterns built on the chosen workflow
with the questions each asks, and every question the task does not answer is put to the person. The
answers come back in the action's own fields:

| field | carries | lands |
|---|---|---|
| `setup` | the answers to the pattern's questions | proposed as settings, where the recommender finds one |
| `done_when` | what one finished run leaves behind | the recipe's Done when |
| `finish_line` | when the routine is done for good | a pending change |
| `never` | what a run must never do | the recipe |
| `produces` | what it exists to produce, required | `outcome:` in `routine.yaml` ([run analytics](run-analytics.md)) |

The routine is saved with its pattern's values. What is specific to it waits as pending changes
(`recommend.at_creation`), and so do the pattern's `grants`: that field is ask-first, because a
pattern that decided which secrets a routine receives would be granting them.

**Recommend for this routine** (`POST /api/routines/{slug}/settings/recommend`). The system model
picks the pattern that fits the routine now and proposes what the routine needs beyond it. Where
exactly one pattern is built on the routine's workflow, that one is taken without asking a model;
where no usable pick comes back, `one-job` is. Switching patterns proposes the new pattern's values
too. Two parts of its prompt (`recommend._prompt`) keep a proposal from granting too much:

- **Folder grants are absolute paths outside the routine's own directory.** Every run already reads
  and writes inside it, so a root there grants nothing. `recommend.without_own_dir` also removes such
  an entry from a proposed list, which costs that entry rather than the whole field.
- **A permission is read by its `effect:` lines.** It is proposed only for something its `with` line
  adds that its `without` line does not already allow. One whose `requires.utils` names a util verb
  is marked `RESERVES`: holding it approves every such call for good, so it is proposed only when the
  task says those calls are approved in advance.

Triggers, the name and the description are never proposed by the recommender.

**Follow another pattern** (`POST /api/routines/{slug}/settings/follow` with `{pattern}`). The
pattern's values that differ from the routine's become pending changes; accepting them makes the
routine follow it.

**Save as new pattern** (`POST /api/routines/{slug}/patterns` with
`{title, summary, when?, workflow?, fields?}`). The routine's values become a new library pattern,
committed to the library repo, which the routine then follows. It is offered when the values match no
existing pattern, and refused by name when one already carries them. A routine that follows no
pattern leaves out by default the fields that name its own resources: schedule, roots, connections,
machines and grants.

**Delete a pattern** (`DELETE /api/patterns/{slug}`). Its followers stop naming it in the same
operation and keep every value they hold. A file that no longer parses is deleted the same way.
`GET /api/patterns` lists every pattern with its followers, which is what the Library tab shows.

## The library

`rsched lint` checks every pattern (`lint_patterns` in `src/rsched/lint/library.py`): it is a sound
document, its values are ones the accept would take, it grants no folder that holds a credential
store, and every rule, permission and workflow it names is in the library. A file in `patterns/` that
is no pattern at all is reported there and passed over by everything that lists patterns, so one
broken file never takes a page down.

Patterns travel with the library repo like rules and permissions. The seed sync installs a shipped
pattern the library lacks and never overwrites one, nor brings back one the operator deleted. So a
corrected shipped pattern does not reach a library that already holds it: a value that must change
there is carried by a one-shot migration, which converts only the keys it names.
