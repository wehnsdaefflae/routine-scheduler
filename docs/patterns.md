# Settings patterns

A routine's settings — its schedule and run gate, what it may do, which general rules it
practises, its budgets, roots, models and finish line — are mostly the settings of its KIND of
work. A **settings pattern** is that kind written down once: a library document every routine of
the kind starts from and is read against. The instruction stays the task alone; a pattern is
where the rest of what a routine is comes from.

## What a pattern is

One YAML file per pattern, `<library>/patterns/<slug>.yaml` (`rsched/library/patterns.py`):

```yaml
title: Watcher
summary: Checks its sources for what is new since the last run, verifies it and delivers …
workflow: watch-and-report        # the abstract workflow the pattern is designed around
when: The job is to keep an eye on sources … and report what is new
asks:                             # what creation must ask when the task does not answer it
  - field: run_gate
    question: Where does new material arrive — which mailbox and senders, which feed …?
settings:                         # every governed value (rsched/settings/fields.py)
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

Every shipped pattern carries `models: {}` as boilerplate, and that used to mean a routine built
on one was born with no `uncensored` role and so no target for a classifier refusal to be
re-driven on. It is harmless: an unset role takes the instance's `system_uncensored_model`, and on an instance
without one `authoring/uncensored_default.py` fills the role at creation whenever nothing named it, so a pattern leaving
`models` empty says "no opinion", not "no refusal recovery". A pattern that DOES name a model
still wins — the fill only ever closes a gap.

A pattern is **immutable**: it is created, never overwritten, and deleted only as a whole. A
routine that should differ from its pattern differs in its own file (an OVERRIDE); a new kind
of work is a new pattern. The library ships twelve, each built on one abstract workflow:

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

One library workflow deliberately has **no settings pattern**: `supervise-a-run`, one rung of the
escalation ladder. No person and no run ever chooses it — the engine starts a rung on it when a
routine's `ladder.enabled` is true and an escalation is due — so there is nothing for a settings
pattern to govern. It exists as a pattern because the recipe is the truth of what a run is, and a
run whose output BINDS another run must be instructed in what a dispatch is and what it may
answer; `engine/oversight/ladder.py` SKIPS the rung outright when the pattern is absent from the library
rather than letting an unknown slug degrade to the builtin fallback recipe.

`curate-and-act` has none either: its `radar` pattern was removed, so a routine built on that
workflow carries its settings as its own, read against no reference. So does
`autoresearch-a-method`: what a hill-climb needs governed is the machine it submits to and the
split it may not read, and until a second routine of the kind exists there is no settled answer
to copy — the first one's own file is the reference.

That is about the RUNG's own workflow, not about being watched. A **watched** routine's pattern may
carry the ladder's three settings like any other governed field — `ladder` (its on/off switch and
`rung_height`, the ladder's height in rungs, config) plus `ladder_turn_interval` and
`oversight_turns` (tuning) are all in the
settings vocabulary, so "routines of this kind are supervised, a rung every 30 turns" is exactly
the sort of thing a pattern says, and the routine page marks a departure from it as an override.

## A routine follows a pattern — it does not inherit from one

`routine.yaml` names it (`pattern: watcher`) and holds **every value itself**: the pattern's
values were copied in when the routine was created, or when it started following the pattern.
Nothing is layered at run time; the file says what the routine IS. The pattern is the
reference the routine page reads it against:

- an **override** is a governed field whose value differs from the pattern's
  (`fields.overrides`); the page marks each one. A routine in a scheduled lane runs on the
  lane's clock, so its own schedule is neither an override nor compared.
- **Identity** fields are the routine's alone and never governed: name, description, a
  webhook trigger's token. Tags are the routine's too, though a pattern may
  carry a starting set.

`GET /api/routines/{slug}/settings` returns the routine's values (`fields`), the field
vocabulary (`meta`), its pattern, the overrides, the pending changes (`draft`) and which
patterns already carry exactly these values (`identical`).

## Pending changes and the one accept

Nothing proposes a change by writing it. A proposal — from creation, from "recommend for this
routine", from following another pattern, from the one-shot migration — is a DRAFT
(`.control/settings-drafts/<slug>.json`, `rsched/settings/drafts.py`): per field, the proposed
value and one sentence of reason, under a message the page leads with ("check the changes i
recommend."). The page shows each pending value in place, highlighted against the saved one;
the person keeps or drops each, edits any other value, and presses ONE **accept changes**
(`POST /api/routines/{slug}/settings`, `{changes, pattern?}`). Every kept change lands in one
validated write — the routine.yaml fields through the PATCH writer, the triggers and the finish
line through their own owners — and the draft is cleared. `DELETE …/settings/draft` discards
the whole proposal. Accepting is refused while a run is active: a live run keeps the
configuration it booted with. The attempt is not lost, though — it is HELD (D178): the settings
page shows the accept waiting with its changes and when the run is expected to end, and at run
end it is replayed through the same accept endpoint. That banner is the WHOLE answer to the
click — a held accept is a state, not a failure, so no error toast goes with it (F761): the
same refusal rendered through the error channel read as a failed click, and the traces show
three presses in 18 seconds. It EXPIRES
instead of applying if one of its fields was decided elsewhere while it waited — an accept
lands whole or not at all, and an older click does not overwrite a newer decision; the page
then says which field moved and the changes are still there to accept again.

A proposed value is validated at the WRITER, before it is stored — a proposal the accept button
would refuse is not a proposal. `rsched/settings/validate.py` is the one judge, and
`drafts.write` calls it on every change: an invalid value is REFUSED there (the `ValueError`
names the offending key and the vocabulary it wanted; the two settings-page routes turn it into
a 422), so nothing invalid can reach the operator's click. The same judge validates a pattern's
VALUES in `settings/patterns.problems`, because a pattern's settings become a new routine's values and its
pending changes. That check used to live in the recommender alone, so "follow this pattern" and
the pattern-diff half of "recommend for this routine" stored values the accept refuses and the
refusal arrived on the click — whole-draft, taking every other kept change with it (F610;
`budgets: {max_minutes: …}` and `connections: {"fau-mail": …}` are the measured cases).

Each field is checked for SHAPE against the accept's own patch model; a field named in
`validate.semantic_checks()` is then checked for MEANING with the exact validator the accept
route runs —
for the two folder grants that is `fsroots.normalize_roots`, the pure function
`config_fields.validate_roots` wraps (absolute once `~`/`$VARS` expand, never a credential
store), so the writer refuses with the very sentence the accept's 400 would carry. It is called
with no current list: a proposal is a NEW grant and never re-asserts a store the loader is
asking the operator to narrow. Before 0.562.0 both fields were `GAP` entries, and
feeld-webui-maintainer's creation draft proposed `fs_write_roots: ["work"]` — stored, then
refused on the accept, taking every other kept change with it. A field in
`validate.whole_field_checks()` answers for itself instead of that pair: `finish_line` and
`triggers` are not patch fields at all — the accept routes them to `runs/finishline.py` and
`patch_merge.reconciled_triggers` — so their own owners are the only judges that apply, and
judging them by the patch model would refuse every value, including the empty ones all 12
shipped patterns carry. `grants` left the `GAP` list the same way the folder grants did: the
judge asks `entities.normalize_grants`, because a creation draft proposed
`grants: {"secrets": ["FAU_USER"]}` — a plural bucket holding bare names where a
`<class>:<name>` entity id belongs — which the patch model takes as "a dict", and the
whole-draft accept then 400d, leaving that routine on its pattern's DEFAULT cadence with its
schedule, permissions and rules unapplied behind the one row nobody could edit out. A draft
stored with that row is still readable: the reader judges each stored row the same way, so the
bad row falls away and the changes beside it accept. Every other field the accept judges by
meaning is judged here by the same function (D335 closed the last nine): `capabilities`
(`capabilities.normalize_capabilities`), the tuning floors (`patch_merge.validate_tuning`), `keep_runs`,
`ladder` (judged over the default block, as the loader reads a stored one), `run_gate` (the
accept's own `RunGateConfig`; "an enabled gate needs a check" is applied only when the proposal
names `checks`, which replaces the stored list), the friendly `schedule`, and — with a server —
library membership for `rules` and shared `reminders`. Only four fields are offered on their
shape alone, each named with its reason in `validate.NO_SEMANTIC_CHECK`: nothing on the accept
route can refuse them beyond the patch model. `tests/settings/test_recommend_coverage.py` holds that
split to a ratchet: a new governable field must be checked, never excused.
`tests/settings/test_proposal_validation.py` pins the refusal per seam, and that every shipped pattern
is still proposable whole. A value needing instance state (a catalog model, a machine) keeps
its semantic half for the click: a filing check stricter than the accept would refuse a
proposal that works — the same line `settings/config_bridge.py` draws for a run's `config_patch`,
which validates its own filing because the engine may not import the web layer.

## Where patterns meet a routine

**Creation.** The creation conversation settles the task, then the pattern: the draft
observation lists the patterns built on the chosen workflow with the questions each asks
(`asks`); every question the task does not already answer is put to the person as a
decision. Their answers ride `create_routine` as `setup`; what one finished run leaves behind
rides as `done_when`, when the routine is done for good as `finish_line`, what a run must never
do as `never`, and what it exists to produce — its outcome contract, required — as `produces`,
which is written into routine.yaml as declared rather than proposed (docs/run-analytics.md,
"Outcomes"). The routine is saved with its pattern's values; what is specific to it — the
setup answers turned into settings (folders, a mailbox watch list for the gate, a cadence), the
finish line, whatever else the recommender finds — waits as pending changes under "check the
changes i recommend." (`settings/recommend.at_creation`). So does the pattern's own `grants`:
an ask-first field is never saved without the person's click, because a pattern deciding which
secrets a routine receives would be a pattern granting them.

**Recommend for this routine** (`POST …/settings/recommend`). The system model picks the pattern
that fits the routine as it now is — the one built on its workflow when there is exactly one —
and proposes what this routine needs beyond it; switching patterns proposes the new pattern's
values as well. A proposal, never a write.

What the recommender is told decides what it proposes, so two parts of its prompt
(`settings/recommend._prompt`) exist because a creation draft got them wrong (2026-11-20):

- **Folder grants are absolute paths OUTSIDE the routine's own directory.** The prompt names
  that directory and says every run already reads and writes inside it, so a root there — or a
  relative one, which can only mean one — grants nothing. `recommend.without_own_dir` also drops
  such entries from a proposed list before the judge sees it (a root the routine already holds
  is kept), so a model that writes one anyway loses that entry rather than the whole field.
- **A permission is read by its `effect:` lines, not its summary.** Each is listed with its WITH,
  WITHOUT and WHEN lines, and proposed only for something the WITH line adds that the WITHOUT
  line does not already allow — the draft proposed `android-actuation` "for observe/navigate",
  which that doc's WITHOUT line says needs no permission. A permission whose `requires.utils`
  names a util VERB (`android:act`, `signal:send`, `mail:send`, …) is marked `RESERVES`: holding
  it pre-approves every such call for good, where without it each call is asked for and approved
  once, so it is proposed only when the task says those calls are pre-approved.

**Follow another pattern** (`POST …/settings/follow`, `{pattern}`). Its governed values that
differ from the routine's become pending changes; accepting them with `pattern` set makes the
routine follow it.

**Save as new pattern** (`POST …/patterns`, `{title, summary, when?, workflow?, fields?}`).
Offered exactly when the routine's values match no existing pattern: they become a new library
pattern (committed to the library repo) and the routine follows it. Refused, naming the
pattern, when one already carries exactly these values.

**Deleting a pattern** (`DELETE /api/patterns/{slug}`). Its followers keep every value they
hold — those were always their own — and stop naming it, in the same operation. A pattern file
that no longer parses (which `rsched lint` names, below) is deleted the same way. The Library tab
lists every pattern with its followers (`GET /api/patterns`).

## What a pattern carries that is easy to miss

- **A run gate.** A pattern for a kind of work that often has nothing to do carries the checks
  that tell (`docs/run-gates.md`); its `asks` collect the specifics (which mailbox, which feed).
- **Shared reminders.** `reminders` lists the curated reminders that belong to its kind of work
  (reach `listed`, `docs/reminders.md`); a follower's `shared_reminders` holds them.
- **A finish line**, when the kind of work ends — usually empty, with an `asks` entry, because
  the finish line is the routine's own.
- **The rules of its kind** on top of the defaults every routine holds.

## The library

`rsched lint` checks every pattern (`lint/library.lint_patterns`): a sound document naming
only rules, permissions and a workflow the library holds — a pattern pointing at a deleted rule
would hand every follower a binding to nothing — and no instance credential store among its
folder grants. Creation copies a pattern's roots into the new routine past the guard the routine
page applies, so such a root is never written there either, and "Save as new pattern" refuses a
routine's values that hold one. A file in `patterns/` that is no pattern at all
(it does not parse, is not a mapping, or is not named by a slug) is reported there and passed
over by every page and flow that lists patterns, so one broken file never takes them down.
Patterns ride the library repo's sync like
rules and permissions; the seed sync only adds a pattern a library lacks, never overwrites one.
That is why a corrected SHIPPED pattern does not reach a live instance: these files are
operator-editable, so an overwrite would discard his wording. A shipped value that must change
on a live library is carried by a one-shot migration instead (D283's `max_total_turns` / ladder / `outcome-first`
convergence was one), which converts only the keys it names against the pattern's own seed
twin and leaves a list the operator narrowed as he left it — a migration that widened one back
would be the silent discard the add-only rule exists to prevent.
