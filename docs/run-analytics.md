# Run analytics: measuring changes, recipe-version health, per-util stats & prompt-cache health

This guide says what the scheduler measures about its routines, where each figure comes from,
and where it is read. Every reading here is computed from records the engine wrote, never from
what a run says about itself. Every reading only reports: nothing on this page reverts a change,
edits a recipe or stops a run.

| question | reading | where a person sees it |
|---|---|---|
| Is the routine producing anything? | [Outcomes](#outcomes-what-a-routine-exists-to-produce) | Changes → a routine → Outcome |
| Did a change help? | [Measuring changes](#measuring-changes-apichanges-develop--changes) | Develop → Changes |
| Is this recipe version worse than the last one? | [The health view](#the-health-view-changes--a-routine--recipe-health) | Changes → a routine → Recipe health |
| What does one run cost? | [The per-run profile](#what-a-run-of-it-actually-costs--the-per-run-profile) | Changes → a routine → Per-run cost |
| Do the turns go to the task? | [Process overhead](#process-overhead-does-a-run-go-to-its-task) | Recipe health, Blocked work |
| What was due and did not happen? | [Blocked work](#blocked-work-apihealthblocked) | Stats → Blocked work |
| Do the utils work? | [Per-util stats](#per-util-execution-stats-stats-tab--global-utils) | Stats → Global utils |
| Is the prompt cache working? | [Prompt-cache health](#prompt-cache-health-stats-tab--the-prompt-cache-card-and-the-cache-column) | Stats |
| Which features does nobody use? | [Census](#disuse-rsched-census) | `rsched census` |

## The two streams

**The usage stream** (`~/routines/.control/workflow-usage.jsonl`) holds one row per LEG of a run:
a resumed or continued run appends another row under the same `run_id`. It outlives the run
directory, which retention removes. A leg's spend (`tokens`, `cached_in`, `cache_write`, `volume`,
`cost`, `notional_cost`) and its `compression` tally are its own. `turns`, `utils`, `referrals` and
`asks_deferred` are the run's running totals, because a resumed leg starts from them.

Every reader therefore counts runs and not rows. `usage_stream.usage_runs`
(`src/rsched/runs/usage_stream.py`) folds the legs once: per-leg fields summed, running totals
taken from the newest leg. Summing rows directly would count a conversation's calls once per reply.

**The health stream** (`~/routines/.control/health-events.jsonl`) holds one row per event that a
run's own page cannot show. Its vocabulary is one table, `EVENTS` in `src/rsched/health/vocab.py`, and
`health/stream.py` is its one parser. `GET /api/health/events` serves the newest rows, filtered by
`routine` and `event` when given (`limit` 100 by default, 2000 at most).

A slug names a routine only for a while: archiving a routine frees its slug for a new one. Runs
are therefore grouped by incarnation (`fleet/incarnations.py`): a run belongs to the first
archive stamped after it started, else to the live routine. Every reader that sums or compares
one routine's runs uses this, so a new routine never inherits an archived one's record.

## Completed budget windows

The finish of a task, or of a recipe-edit leg, freezes the window that ended, before the review
leg and the close-out spend anything more. The record is the finish event's `budget_window` and
`budgets.finished_window` in `status.json`:

| field | meaning |
|---|---|
| `kind`, `status` | `task` or `edit`, and that leg's own verdict |
| `base_turn`, `window_turns` | the turn the window started at, and the turns it took |
| `max_turns`, `max_total_turns` | the ceilings in force |
| `wall_limit_s`, `elapsed_s` | the wall-clock ceiling (null means unlimited) and the active seconds |
| `budget_stop` | the `resource` and `limit` that armed the reserved finish turn, or null |

`limit` is in the budget's own unit, so a wall-clock stop is in minutes. A resume moves the
record into `budgets.legs`, which keeps the last four windows; each finish event keeps its own for
the life of the transcript. A window that ended without a finish has no record, and nothing
reconstructs one from the current configuration.

## Recipe versions

A routine's recipe is `main.md`, `stages/` and `tuning.yaml`. Its **version** is the last commit
that touched any of those files, not the repository's HEAD, because every run's autocommit moves
HEAD (`src/rsched/library/recipe_versions.py`).

At run start the engine resolves the current version. Uncommitted recipe edits are first committed
alone as `recipe: pre-run snapshot`, so each version is a real commit that can be reverted. The
hash is written to `status.json` and to the usage row as `recipe_commit`. A directory without git
history, such as a conversation's, records null, and so does a run whose snapshot failed: a run
is never attributed to a version it did not run.

Two more stamps ride the usage row of every depth-0 run:

- `library_commit` is the library's HEAD at the run's end. A rule revision reaches every holder
  at once and moves no recipe version, so this is what dates it.
- `fingerprint` names everything that made the run (`engine/finish/runrecord.py`): `engine`,
  `model`, `model_id`, `effort`, `deliberation`, a hash of the `config` that shapes behaviour, and a
  hash of each held rule in `rules`.

## The health view (Changes → a routine → Recipe health)

`GET /api/routines/{slug}/health` serves `measures/run_health.py`: the routine's depth-0 runs
bucketed by recipe version. A version row carries `runs`, `ok`, `partial`, `failed`, `aborted`,
`fail_rate`, `turns_median`, `volume_median`, `volume_runs`, `overhead_median`, `overhead_runs`,
`asks_deferred` and the first and last stamps.

- `volume_runs` and `overhead_runs` say how many runs their median rests on. With no
  measured run `overhead_median` is null but `volume_median` is 0, which would read as the best possible
  version, so read it beside its count.
- `asks_deferred` counts decisions the runs did not get: a deferred ask, or a blocking one that
  timed out, was parked, or ended with an abort.
- `inferred_runs` counts runs without a stamp, attributed by date to the newest recipe commit not
  after them. The table shows them as `date-mapped`, and they can be off by one run around a
  change.

The payload also carries `regression`, `trend`, `endings`, `overhead_threshold` and `cautions`, the
tallies of the routine's reminders and rule assists (`measures/health_cautions.py`).

How recipe versions have done is development information, so it lives in the routine's development
view and not on its production page ([the console](#in-the-console-production-and-development-apart)).

### The regression flag

`regression_flag` in `measures/regression.py` compares the runs just after the newest recipe change
with the runs just before it, by fixed thresholds:

| constant | value | why |
|---|---|---|
| `REGRESSION_WINDOW` | 5 | about a week of a daily routine; one flaky run is a fifth of the sample |
| `MIN_RUNS` | 3 | with two runs a side, one failure alone would clear the fail-rate threshold |
| `FAIL_RATE_JUMP` | +0.4 | one more failure in five is flake, two are a pattern |
| `BALLOON_RATIO` | 2.7 | growth of median turns or volume beyond what unchanged routines show |
| `TURNS_FLOOR` | +5 | a two-turn routine that takes three has not regressed |
| `VOLUME_FLOOR` | +2,000,000 | the same floor for volume, and the only guard where the earlier side has none |

The values are measurements of ordinary variation, not preferences. Re-measure them when the
fleet's size changes materially, when the engine changes what a run costs, or yearly. The harness
is the `scheduler-builder` routine's `scripts/regression_constants`, which uses the functions of
`measures/regression.py` itself; which percentile a constant sits at is the operator's choice.

The cost half reads `volume`, because `tokens` leaves the prompt cache out and would miss a routine
that re-reads a huge prefix every turn. A run with no measured volume is no reading, never a zero.
`partial` counts as not ok: a change that makes runs exhaust their budgets is a degradation.

The result is `{evaluated, flagged, reasons, before, after}`. A flag shows as a banner in the
routine's development view and turns the one development line on its production page into a
summons.

### The time-window trend

`recent_trend` applies the same thresholds to the last five depth-0 runs against the five before
them, whatever recipe produced either side. The version-keyed flag cannot see a library rule
revision, which reaches every holder without moving a recipe; the trend can. It needs no git
history, so a conversation gets one too.

The engine also evaluates the trend at the end of each run, once the run's own row has landed, and
files `cost_trend_degraded` while it is flagged (`engine/loop/runend.py`). The **Cost regressions** panel
on Stats reads those events: `GET /api/health/cost-regressions?days=<n>` (30 by default, 365 at most)
folds them to the newest finding per subject.

#### What a run of it actually costs — the per-run profile

`cost_profile` in `readmodels/costs/per_run.py` answers what one run of a routine costs. Its shape is
`{slug, runs, typical, typical_window, baseline, recent, trend}`:

- `typical` is the median over the routine's last `typical_window` runs (`TYPICAL_WINDOW`, 10), with
  its own `runs`.
- `baseline` and `recent` are the two windows the trend compares, each with its `runs_detail`.
- `trend` is `recent_trend`'s verdict, passed through unchanged.

Each window carries `runs`, `measured`, `volume_median`, `volume_max`, `notional_median`,
`notional_priced` and `turns_median`, so a reader can say how many runs a figure rests on.

**Every cost reading covers a bounded number of recent runs.** A median over the whole history
would answer for releases the routine no longer runs on.

`GET /api/changes/{slug}/cost` serves the profile and `static/views/changes/cost-panel.js` renders it
under Outcome: first what the routine produces, then what a run of it costs. The panel states the
window behind each figure. `tests/readmodels/costs/test_cost_profile.py` holds the profile's medians
to the flag's, `tests/web/fleet/test_cost_profile.py` pins the route, and
`tests/ui/changes/test_cost_panel.py` the panel.

#### Whose regression is it — attribution before the finding names anyone

A degraded window does not say why it degraded; a slow host degrades everything that runs on it.
Before a finding names a routine, `measures/trend_attribution.py` reads the same window across the
fleet: every other routine with at least `MIN_RUNS` runs inside the subject's span and before it is
judged against its own baseline by the same flag.

| `scope` | when | what the row says |
|---|---|---|
| `host` | at least 3 comparable routines, and more than half of them degraded too | a condition of the host; `routine` is empty and `detected_on` names where it was read |
| `routine` | at least 3 comparable routines, and no such majority | this routine's own degradation |
| `unattributable` | fewer than 3 comparable routines | filed under the routine, with no claim about the cause |

The majority is strict: exactly half does not make a host condition. The degradation is reported
under every verdict; attribution changes only who is named. The row also carries `peers_compared`,
`peers_degraded`, `fleet_share`, `window` and both sides' medians and fail rates.

A run end is not a run, since a resumed run ends once per resume. `log_health_event` therefore
files `cost_trend_degraded`, `cache_read_degraded` and `hook_stream_diverged` at most once per routine
in 12 hours (`REPEAT_COOLDOWN_HOURS`). A blocked-work event may never have such a cooldown: each of
its rows is a separate fact, and a suppressed one would be uncounted.

### How a partial finish ended

`endings` counts the routine's last week of `budget_exhausted` and `run_partial` events. Both are
`partial` in the usage stream, yet one is a routine that outgrew its ceiling and the other a routine
that chose to stop. `last_detail` names the budget.

`corrected` counts the endings of this kind whose run was later resumed and finished `ok`. Such a
finish files a `run_corrected` event whose `superseded` names the events it resolves
(`rsched/health/correction.py`). The original rows stay, because the stream is append-only; the readers
resolve them.

### One-click roll-back

`POST /api/routines/{slug}/recipe/revert` with `{"commit": "<hash>"}` restores the recipe files to
their state just before that commit and commits only those paths. `routine.yaml` and `state/` are
never touched. The revert is itself the next recipe version. While a run is active the revert is
queued and applied when the run ends.

## Measuring changes (`/api/changes`, Develop → Changes)

The regression flag sees one kind of change through a few coarse signals. This layer measures every
change that can alter what a routine does, from the runs themselves, with nothing declared.

- **What made a run** is its `fingerprint`. The config hash covers the fields in
  `runrecord.BEHAVIOUR`: models, efforts, connections, machines, the root check, grants, budgets,
  permissions, shared reminders, capabilities, read and write roots, the ladder, action chaining
  and charts. Every other field is listed in `runrecord.NOT_BEHAVIOUR`: identity, schedule,
  retention, and what is measured as its own component. `tests/engine/finish/test_runrecord.py` fails
  on a field in neither list, since a field hashed by default would make every schedule edit read
  as a change of behaviour.
- **How it went** is its `quality`: `owed`, `met`, `unmet` and `not_due` accounting lines,
  `stages_skipped`, claims `challenged` and `disputed`, `holds`, `schema_retries`, `interventions` by
  a person, `elapsed_s`, `cache_read` and `cache_write`. Where measured it also carries
  `frictions`, `prompt_chars` (the system prompt's size per section), `overhead` and `review`.

The output of a run is never scored, because a routine's input differs from run to run. The process
stays comparable. `measures/changes/signals.py` reads fifteen signals per run in three dimensions:

| dimension | signals |
|---|---|
| correctness | failed or aborted runs, claims challenged, claims disputed, holds, failed util calls |
| completeness | owed lines met, lines unmet, partial finishes, stages skipped |
| effectiveness | median volume, turns and minutes; interventions; schema retries; cache read share |

Each signal has a direction and a noise threshold, and a median also needs an absolute floor. A
signal is compared only among runs that counted it the same way: when a release changes what a
signal counts, `COUNTED_SINCE` moves and older runs have no reading for it.

`measures/changes/keys.py` reads each run's behaviour key, and `measures/changes/effects.py` calls each
boundary between consecutive runs with different keys a change. Up to five runs on each side, all of
one key, are judged signal by signal, and the change gets one verdict:

| verdict | meaning |
|---|---|
| `improved`, `regressed`, `mixed`, `no effect` | both sides had at least three runs |
| `measuring` | the newest change, still collecting runs |
| `too few runs` | another change came before this one had its runs |

The daemon recomputes this fold in a thread after every burst of run events
(`readmodels/warmer.py`), so a page finds it ready.

### The moment test

The verdict above needs three runs of one key on each side, and most changes never get them. Each
change therefore also carries `frictions`, a reading that needs two
(`measures/changes/moment.py`, after Harness², arXiv 2610.14224): a failure that repeated before an
edit is a property of the routine, and the edit is judged by whether that failure came back.

**Signatures** name a failure the same way in every run (`measures/frictions.py`): `schema`,
`script:<name>` and `util:<name>` for a non-zero exit, `edit_miss`, `read_miss`, `memory_cap`,
`refused:<kind>`, `deferral:<rung>`, `budget:<resource>` and `unmet:d<n>`. A `shell` exit, an endpoint
error and a model refusal are not signatures, since no change to a routine addresses them, and neither
is an exit the callee's own docstring declares informational, since nothing went wrong at all. A run
counts once per signature.

- A signature in at least two of the runs before the change is `chronic`. Afterwards it is
  `fixed` or it `persists`. One in no run before and in two after was `introduced`.
- Where a side is too short, the window reaches across the neighbouring change and names it in
  `confounded`. The reading then belongs to those changes together.
- A recipe commit may carry a line `Addresses: <signature>[, …]`. Each named signature is judged on
  its own in `aims`: `fixed`, `persists`, `measuring`, or `unfounded` when the runs before never
  repeated it. A commit range that cannot be read leaves `aims` null: unknown, not "none declared".
- A run with no recorded `frictions` is left out of both sides, because unknown is not clean.

### Across the fleet

What reaches many routines is judged across them, pooled (`measures/changes/fleet.py`). Each routine
adds the runs on either side of its boundary, its cost signals divided by its own median, so a large
routine and a small one weigh the same.

- **Releases** (`releases`) are judged apart from a routine's key, because several can land in a day.
  A routine whose own key changed at the same run is `confounded` and left out. `smeared` is the
  median number of other releases inside the pooled windows; 0 means the release was judged alone.
  A row carries `volume_ratio` and `met_rate_delta`.
- **Model and rule changes** (`fleet`) are rows per kind, name and from → to. `alone` is the verdict
  pooled over routines where it was the only change; `together` is the pooled verdict of the batch it
  came in.
- **The fleet by week** (`timeline`, `measures/changes/timeline.py`) counts each routine once per ISO
  week, with the week's releases and models. Its `recipe` block says what share of the week's settled
  recipe changes could be judged at all.

`GET /api/changes` serves these with `archived`, one line per routine in `routines`, and
`measured_runs`. Archived routines count in the fleet readings, since they did run on those releases.

### One routine

`GET /api/changes/{slug}` serves `changes` (newest first), `timeline`, `evaluable`, `contracts` and
`model_fit`.

- **`evaluable`** answers whether the recipe may be edited again yet:
  `{routine, recipe_commit, runs_on_recipe, min_runs, evaluable, newest_change}`. An edit made before
  the previous one has its runs destroys its own evidence. It counts the runs of the current recipe
  commit and not the newest change's `runs_after`, because a model switch opens a new window while the
  recipe stands unedited. A routine whose recipe commit cannot be identified is not evaluable. Nothing
  refuses an edit on this ground; [docs/limits.md](limits.md) says what that leaves open.
- **`model_fit`** (`measures/changes/model_fit.py`) groups the routine's runs by the model, provider id,
  effort and deliberation that served them. One routine's runs on a model say nothing about another
  routine.

### The change contract — what the proposer PROMISED

A general verdict does not say whether a change did what it was made for. A proposer may therefore
write a contract beside the change, before the evidence exists. It is one row in the routine's
`state/changes.jsonl` (`rsched/measures/changes/contract_record.py`):

```json
{"change": "…", "component": "…", "targets": ["friction:schema"],
 "direction": "down", "runs": 3, "rollback": "<commit>"}
```

`direction` is `down` or `up`, and always about the raw figure, never about "better". `runs` is how
many runs on the changed key the proposer wants before the claim is judged, from 2 to 20. The
optional `items` lists the ledger ids the change closes.

A target names a signature that already exists: `friction:<signature>`, `health:<event>` or
`signal:<name>`. `contract_record.problem` refuses anything else, because a mistyped target would wait
for its runs for ever and look honest doing it.

`measures/changes/contracts.py` scores each target over the runs before the contract and the runs of
the changed key after it:

| verdict | meaning |
|---|---|
| `confirmed` | it moved the way the contract said |
| `no_effect` | it did not pass its threshold |
| `regressed` | it moved the other way; the only verdict that argues for the `rollback` commit |
| `underexposed` | too few runs on the changed key yet, or a side with no reading |

The contract takes the first verdict that any target has, in the order regressed, underexposed, no
effect, confirmed. `general` carries the rate verdict of the change it sits on, so the targeted
reading is never read alone. A signal target uses the thresholds of the general verdict; a friction
or health target must move by half of its side's runs (`SHARE_MOVE`).

One bound to know: a health event or signature younger than the earlier runs reads as zero on that
side, so a contract about something brand new can be confirmed against runs that could not have
recorded it.

An item a contract names, and whose signature came back, reads `recurred` on the Items page
([docs/items.md](items.md)).

### Rebuilt records

Some older rows carry a fingerprint reconstructed from git history rather than recorded by the run.
Such a row says `source: "reconstructed"` and lists what could not be recovered in `unknown`. **An
unknown component is a wildcard**: it never makes a change. Every verdict that rests on a rebuilt run
carries `reconstructed`, and the console marks it `≈`.

### In the console: production and development apart

The rail keeps two kinds of information apart. **Work** and **Fleet** are production: the routines
doing their jobs, and what they need from a person. **Develop** (Changes, Stats, Library) is
development: how the system is changing and whether that helps. Develop pages carry a `development`
kicker and the iris tint.

- **Changes** (`#/changes`, `views/changes/page.js`) shows the Weeks strip, Releases, Model & rule
  changes, and Routines.
- **One routine** (`#/changes/<slug>`, `views/changes/routine.js`) shows, in this order, Outcome,
  Per-run cost, Weeks, Changes, Model fit and Recipe health. A change's row opens onto its signal and
  moment tables.
- **The production page** (`#/routine/<slug>`) carries one line about any of it
  (`views/routine/dev-line.js`, `GET /api/changes/{slug}/summary`). It becomes a summons when the
  newest change regressed or the newest recipe change is flagged.

Every mark carries a glyph and a word in its tooltip, so no state is told by colour alone. The pages
re-read when a run finishes or the connection returns, debounced (`views/changes/run-finished.js`).

## Per-util execution stats (Stats tab → Global utils)

The engine counts every util call by outcome and writes the counts to the run's usage row:

| outcome | meaning |
|---|---|
| `ok` | exit 0 |
| `error` | the util ran and failed |
| `usage_error` | exit 2, the argparse convention for bad arguments; the corrected call costs no extra turn |
| `missing` | no util of that name in the library |
| `denied` | a permission refusal |
| `rejected` | a malformed call |

Denied and rejected calls never reach the executor, so they are counted where the action is
validated (`engine/actions/diagnosis.py`). A person's slash command counts like a run's call. `list` and
`show` are discovery and never count, and neither does a call that the run's abort ended. A child
run's row carries its own counts; the read model sums rows at every depth, so a parent never adds
its children's.

`readmodels/stats/util_calls.py` joins three sources: the library's git history (created, last
revised), the usage stream (outcomes, first and last call), and the retained transcripts of runs
whose rows carry no `utils` key. Those transcripts hold executed calls only, so their denied and
rejected counts are missing.

The Stats tab computes the table on each request. A second copy is written for the `util-stats`
util, which runs in a jail and cannot read the stream: `daemon/watches/util_stats_snapshot.py` rewrites
it once per burst of run events, after 5 seconds of quiet and at most 60 seconds late. A run started
outside the daemon publishes no event, so the next run the daemon starts brings its figures in.

## Output compression (Stats tab → Output compression by routine)

Lossless output compression spends run time to save tokens, and this table shows which of the two it
does per routine (`readmodels/costs/compression.py`). Each run tallies what the compressor did into its
usage row, by status: `applied`, `unchanged`, `fallback` or `skipped`.

| column | meaning |
|---|---|
| candidates | successful command outputs that were looked at |
| attempts | those the compressor ran on: applied, unchanged and rejected together |
| applied | previews that replaced the text the model read, with their share of attempts |
| ~tokens saved | the characters saved, divided by 4; an estimate, never a bill |
| rejected | the field `fallback`: the encoding failed its own check, and the original was kept |
| no gain | the field `unchanged`: an encoding fitted, but gave no smaller complete preview |
| time | the compressor's wall clock, whatever the outcome |

A rejection costs the same time as an application, so a routine with more rejections than
applications is marked. `since` names the oldest counted row. The mechanism is described in
[docs/output-compression.md](output-compression.md).

## Outcomes: what a routine exists to produce

Every other reading judges the process. A routine can pass all of them and produce nothing, so a
routine declares what it is for, in `outcome:` in its `routine.yaml` (`config/outcome.py`):

```yaml
outcome:
  principal: the operator
  measures:
    - {id: interviews, label: interviews booked with a client, kind: count, better: higher}
```

There are one to six measures. A `count` is a running total; a `level` is a current reading.

The routine's own `scripts/outcome.py` prints one JSON object, `{"<id>": <number>}`, on its last
line. The engine runs it in the run's jail after the last turn of every depth-0 run, with no
secrets and a one-minute limit (`engine/finish/outcome.py`), and checks only the shape. The result
is `outcome_measures` in `status.json` and in the usage row: `{"values": …}`, or `{"error": …}` when
the script failed or printed no number at all. A failure is never a zero.

A measure can be honestly absent — a median over a day with no send, a ratio with a zero
denominator — and a routine pushed to print a number anyway prints a lie the ranker reads as a
perfect score. So an absent measure costs its own reading and no other: the numbers the script did
print are recorded and the ids it could not are named beside them, `{"values": …, "absent": [id, …]}`.

`measures/outcome_series.py` reads the series back over a window of weeks, 4 by default. Per measure
it gives the first and last reading, the change, how many runs of the window could not compute it
(`absent`), and for a `count` also `per_unit`: the volume spent per unit of progress, null when there
was none. Beside them stand the window's runs, volume and notional cost. `GET /api/changes/{slug}/outcome?weeks=N` serves it (1 to 52 weeks), and the Outcome
panel leads the routine's development view.

A new routine is created with its contract. `create_routine` refuses a creation without `produces`
(`authoring/outcome_contract.py`): one `principal:` line, then one line per measure in the person's
words.

```
principal: the operator
interviews · count · higher — interviews booked with a client
```

Scaffolding writes the contract to `routine.yaml`, gives `## Done when` a line that names the measures,
and writes a stub `scripts/outcome.py` (`authoring/outcome_stub.py`), so the first run records a reading
rather than an error. The stub counts from `state/outcome.json` and reports 0 for a measure that file
lacks; for a `level` that 0 is a placeholder. A later run replaces the stub with real counting. The
setup surface keeps the contract mandatory
([docs/rules-permissions.md](rules-permissions.md), "The outcome row").

## Process overhead: does a run go to its task?

An outcome says what a routine produced. This says what its runs spent their turns on. A run that
mostly reads its own recipe and keeps its own records is a failure that every other reading can miss.

**Per run** (`measures/overhead.py`), every landed action goes into one of four buckets, decided from the
action and its recorded observation:

| bucket | what lands there |
|---|---|
| `task` | the work, including product data in `state/`, `report`, `ask_user` and what child runs handed back |
| `process` | memory, rules, goals and jobs; a file action whose every target is a process artefact |
| `friction` | a held action, a deferred finish, a refusal, a failed util or script, a rejected reply, a chained action that did not run |
| `by_rule` | the finish, the outcome script, and a read of the run's own `main.md` or stage file. An action the engine performed for a rule belongs here too and is left out of every count, since no turn went to it |

A process artefact is the recipe, `.memory/`, `inbox/`, `runs/`, an engine-owned `state/` file, or a file
whose name carries one of the words ledger, backlog, journal, worklog, changelog, tracker or log.
Outside the routine's own directory only the first four words count. A `shell` command's non-zero exit
is not friction, since a search that finds nothing exits non-zero too.

**Friction is judged by a call's outcome, not by its exit code.** A util or script may declare in its own
docstring header that a code is an answer (`informational-exits: 2` — a poll in progress, a gate armed
and running). The engine marks such an observation at the moment it records it, because the declaration
lives in the callee's docstring and a reader of the kept transcript cannot go back and read it
(`informational_exit`, written by `engine/observations/outcome.py` and asked with
`runs/transcript.is_informational_exit`). A marked exit is not charged: the call did what it was asked,
and the action lands in the bucket it was aimed at. The mark is set only when the declared code was the
one thing wrong with the observation, so nothing beside it is silenced, and an unmarked non-zero exit —
a tool that declares nothing, or a row written before the mark existed — keeps counting exactly as
before. The same rule governs the friction signatures below, for the same reason.

Without this, a routine whose own tooling answers in exit codes reads as harness friction every time it
succeeds, while the calls that really failed read identically — so the two cannot be told apart, which
is the one thing the reading exists to do. It can only ever lower a share, so it cannot put a routine
over the bar, which is what the calibration below is protecting.

`process_share` is process and friction together, divided by all four buckets. `by_rule` stays in the
denominator and out of the numerator, because the numerator is what a recipe revision could remove.
The record is `overhead` in `status.json` and `quality.overhead` in the usage row.

**The review leg is measured apart** (`engine/finish/reviewleg.py`). A run whose record gave it a reason
looks back once at its end and curates `.memory/`. That span is in neither `overhead` nor `frictions`;
`quality.review` holds its `reasons`, `turns`, and what it `wrote` and `deleted`. Its tokens are the
run's. `.memory/.reads.json` counts which notes runs read and which they were pointed at
(`engine/memory/notereads.py`); a note unread for 20 runs is named to the review leg, which may fold it
into another.

**Per routine** (`measures/overhead_reading.py`), the reading is the median `process_share` of the newest
5 measured depth-0 runs under the current recipe, judged from 3 runs on, against the fleet bar
`THRESHOLD`, 0.27. A recipe revision therefore resets the window.

- A run with fewer than 12 actions (`MIN_ACTIONS`) is left out: in a run that short, a single
  bookkeeping action decides the share.
- There is one exception to the reset. When the newest 3 measured runs are all over the bar, whatever
  recipes they ran, and at least one ran the current recipe, the routine is over it (`persistent`).
  Otherwise a routine whose recipe changes after every run would never be judged.
- A run without a recorded share is unmeasured and left out, never a zero.

The bar is calibrated and must not be moved without re-running the calibration. It is the middle of
the gap between two groups of routines whose runs were classified by hand:

| judged by hand | routines | task share by hand | median reading |
|---|---|---|---|
| dominated by bookkeeping | 12 | 25–49 % | eleven from 0.277 to 0.583, one at 0.206 |
| healthy | 8 | 61–80 % | 0.136 to 0.263 |
| borderline, not scored | 4 | | 0.223 to 0.267 |

The one miss, `self-audit`, shows the method's limit: bookkeeping kept in a file named for its subject,
or worked through the routine's own scripts, is invisible to it. The outcome series is the
complement, since a routine whose outcome stays flat while its runs finish `ok` shows there.

Four rules were tried and rejected, because each put a healthy routine over the bar: counting `report`
and `ask_user` as process, counting every `state/` read, leaving the finish out of the count, and
matching `changelog` outside the routine's own directory.

A reading over the bar goes to three places:

- **Blocked work**, as `process_overhead_high` with `median`, `threshold` and `runs`, at most once a day
  per routine (`measures/overhead_alarm.py`).
- **The setup surface**, as the `recipe:overhead` note, which `rsched validate` prints too
  ([docs/rules-permissions.md](rules-permissions.md)).
- **The run itself**, as one `PROCESS OVERHEAD:` line in the FINISH block of its boot digest
  ([docs/prompt-anatomy.md](prompt-anatomy.md)).

Recipe health shows the median per recipe version whatever it is, so a drift towards the bar can be
seen before it is reached.

## What a run costs (`volume` and `notional_cost`)

Four contracts hold for every cost figure:

1. **Cost is volume, never `tokens`.** `tokens` is fresh input plus output, which a token budget
   meters. It leaves the prompt cache out, so it ranks a run that re-reads a huge prefix every turn
   among the cheap ones.
2. **Dollars come from one source per route.** No figure is borrowed, averaged or estimated.
3. **Unpriced stays unpriced.** A model without a published price has no dollar figure, and no 0.
4. **Cache reads alone cannot tell a working cache from a broken one.** The share of reads in all
   cache traffic can ([below](#prompt-cache-health-stats-tab--the-prompt-cache-card-and-the-cache-column)).

`usage_stream.spend` is the one definition of a row's spend. `volume` is all four token classes
together: fresh input, output, cache reads and cache writes. Every cost ranking reads it: the trend, the
version table, the change signals, model fit, the Stats tables and the monthly series.

`notional_cost` is what the leg costs at list price, fixed when each completion finishes
(`endpoints/catalog/prices.py`), so a recorded figure uses the prices of its day:

| route | source of the price |
|---|---|
| metered, with a bill on the reply | that bill |
| OpenRouter, Nano-GPT | the prices the provider publishes for that exact model id |
| a subscription login | the model's list price in the public reference catalog, under its shared name |

A gateway reports a subscription call as costing 0. That is kept as `cost`, and the notional figure is
still the list price. The rates are re-read with the model limits into `.control/model-prices.json`,
whose `unpriced` list names every configured model without a price.

**A free route is not an unpriced one.** A price of 0 is a figure, and `notional_cost` is 0.0. It is null
only when no completion had a price, or when a call used a token class whose rate is not published.
Every Stats slice and monthly cell counts the unpriced runs as `unpriced_runs` beside its `notional`, so
a sum never hides what it leaves out.

### …and what a cost BUDGET meters (`budgets.max_cost`)

`max_cost` is checked against `dollars_spent` in `endpoints/usage.py`: the notional figure, and a
reported `cost` only where no notional one exists.

- On a metered route the cap is real spend, because the provider's bill is the notional figure.
- On a subscription route it is list-price dollars. A run can reach the ceiling having been billed
  nothing; it is the only dollar figure such a route has.
- On an unpriced model the cap meters 0 and never trips. Set a token or turn ceiling there.

## Prompt-cache health (Stats tab → the `prompt cache` card and the `cache` column)

Every slice carries both halves of the cache traffic: reads (`tokens_cached`), which are cheap, and
writes (`tokens_cache_write`), which cost more than fresh input. When a transport stops reusing its
session, the static system prompt still hits, so the reads stay large while the whole conversation is
written again every turn. Only the ratio shows it.

- `cache_read_share` in `endpoints/usage.py` is reads divided by reads plus writes. It is null when the
  transport reports no cache traffic: a route that does not cache is absent from this reading.
- Stats shows the share for the instance and per row, marked under 50%. Read the rows: one bad
  endpoint beside healthy ones disappears in a total.
- A run whose share is under 0.5, with at least 200,000 tokens of cache traffic, files
  `cache_read_degraded` with `cache_read_share`, `cache_read_tokens` and `cache_write_tokens`
  (`engine/loop/runend.py`).

Per-call detail is in the run's `llm-tasks.jsonl`. In a healthy run `cached_in` grows turn over turn; in
a broken one it stays at the size of the static prefix while `cache_write` follows the conversation.
The file's phases are `started`, `attempt`, `finished` and `failed`, on one call id. An `attempt` row
means a retry: `attempt` is the try now starting, `tries` the most allowed, `after` what ended the last
one, and `retry_in` the wait. The console shows such a call as `retrying`.

## The BETWEEN-runs prompt-cache gap (Stats tab → Between-runs prompt-cache gap)

**The gap between two fires is a separate bill.** The provider's cache expires between them, so the
first turn of the next fire writes the whole prefix again instead of reading it.
`readmodels/costs/cache_gap.py` measures this per routine, and `/api/stats` carries it as `cache_gap`.

The source is each retained run's transcript, because the usage row only has a leg's sums. The first
metered `assistant_action` within the first 200 lines is turn 1:

| turn 1 | counted as | priced |
|---|---|---|
| has `cached_in` | `warm` | no premium |
| has `cache_write` and no `cached_in` | `cold` | `cache_write` × (write rate − read rate) |
| has neither | `nocache`: the endpoint reports no cache traffic | never |
| cannot be read | `undetermined` | never, and never zero |

- `priced_cold` is the number of cold fires that have a price; `per_cold_fire` divides by it. A cold fire
  whose model has no published rate counts in `unpriced`.
- `premium_usd` is an upper bound, because a warm first turn also writes part of its prefix.
  `warm_read_share` shows how much of it is read, and `warm_write_tokens` carries what is written and not
  priced.
- Child runs are excluded: a child's first turn follows its parent's live session. Conversations have
  rows of their own.

## A cooling primary model (`model_failover`, `model_chain_exhausted`)

A model's `fallbacks` make a failing primary survivable: the turn moves on and the run finishes `ok`. The
fleet can therefore spend its day on second-choice models while every run looks fine.

- `model_failover` is filed on every switch (`engine/models/fallback.py`): `model` (the head of the chain,
  the key to group by), `from_model`, `to_model` and `reason` (`rate_limit`, `auth`, `server`, `refusal`,
  `empty` or `other`).
- `model_chain_exhausted` means a role's whole chain was unusable in the middle of a turn. It carries
  `model`, `last_model`, `cooldown_s`, `chain_members` (for each: whether it is cooling, for how long, and
  whether its failure outlasts a cooldown) and `not_cooling`. A failover costs money; an exhausted
  chain costs the run.

Read both by the head and not by the count: many events sharing one `model` mean that primary is not
serving the fleet. A switch only moves forward within a run, so several events of one run are
successive members failing. The one exception is the last resort, described in
[docs/endpoints.md](endpoints.md); its switch carries `last_resort: true` in the transcript.

## Token pace — anticipating the budget, not reporting the bill

`readmodels/stats/token_pace.py` carries this month's rate to the end of the month: per routine on its
card, and for the instance as a chip at the head of Stats (`GET /api/routines-token-pace`). A
subscription's window is spent by every routine at once, which no single card can show.

No ceiling is claimed. Token budgets are unlimited by default, and the limit that really binds is the
subscription's, which belongs to whoever holds the login. No projection is offered before 15% of the
month is gone, since one heavy run on the first would project thirty times itself. `elapsed_frac` always
stands beside the figure. Both `tokens` and `volume` are carried, because which of them uses up a budget
depends on the route.

## Blocked work (`/api/health/blocked`)

The readings above measure runs that happened. 22 health events record the opposite, work that was due
and did not happen, or a condition that stops it:

| group | events |
|---|---|
| fires that produced no run | `fire_refused`, `lane_fire_refused`, `fire_paused`, `lane_fire_paused`, `fire_missed`, `lane_fire_missed`, `oneshot_skipped` |
| lane chains | `lane_chain_stopped`, `lane_chain_member_skipped` |
| the daemon and the deployment | `scheduler_tick_error`, `postdeploy_failed`, `commit_failed`, `backup_stale`, `migration_expired`, `migration_due_soon` |
| a turn or a finish that could not be served | `model_chain_exhausted`, `finish_gate_failed` |
| owed and not delivered | `obligation_overdue`, `answer_undelivered`, `item_dropped_live`, `process_overhead_high` |
| a disk filling | `data_heavy` |

No run page or Stats slice can carry these for the fleet: most of them leave no run, and an exhausted
chain is usually one shared provider failing many routines at once.

`GET /api/health/blocked?days=<1..90>` (7 by default) folds the stream (`health/reads.py`) to one row per
event and subject, newest first. A row has `event`, `means` (the label to show), `subject`,
`subject_kind`, `first_ts`, `last_ts`, the newest `detail`, and one of two magnitudes:

| `kind` | magnitude | events |
|---|---|---|
| `incident` | `count`: how often it happened | all others |
| `standing` | `standing_hours`: how long it has stood; there is no `count` | `backup_stale`, `migration_expired`, `migration_due_soon`, `obligation_overdue`, `process_overhead_high`, `answer_undelivered`, `data_heavy` |

The two are never added, because a standing condition's watcher files a row a day for one fact.
`subject_kind` says what the subject names: `routine`, `lane`, `repo`, `item` or `instance`. A lane id can
look like a slug, so only the event tells them apart. `incident_total` 0 with `standing_rows` 0 is the
healthy reading, and the panel shows it, since an absent panel and a healthy one look the same.

**Who can clear it.** `readmodels/health/operator_blocks.py` marks the rows that nothing inside the system
will clear, with `operator: true` and `waiting_on_you`, the sentence that says what to do:
`backup_stale`, `fire_paused`, `lane_fire_paused`, `oneshot_skipped`, `lane_chain_member_skipped`,
`answer_undelivered` and `data_heavy`. `operator_total` counts these rows, one per thing to fix, and is the badge beside
Stats in the rail. The rest clear themselves; a badge that counted them would never be dark.

**Whether it still holds.** `readmodels/health/conditions.py` asks, for each condition that can be asked
about now, the reader that already decides it: the pause switch, the backup watch, the answer queue,
the lanes, the obligations, the overhead reading, the migration markers, the data watch. A row known to be over is
`resolved`: it leaves the table, `standing_rows` and `operator_total`, and one line names it. Only
`incident_total` still counts it, because the occurrences did happen. A condition that cannot be told
keeps counting.

**A corrected run leaves the fold.** When a run is resumed and finishes `ok`, its superseded rows are no
longer counted. `lane_chain_stopped` keeps its row, marked `corrected`: the run's verdict changed, but the
chain's remaining members still never ran.

### Owed work

A daily sweep (`daemon/watches/owed.py`) brings back what nothing else would:

- `obligation_overdue` names a routine that has left one of its own obligations open for more than a
  week. An obligation that waits on somebody else does not count: one waiting on the operator becomes
  an `owed-obligation` card on the Decisions page, one waiting on another routine that runs is that
  routine's, and one waiting on the outside world is left alone for 30 days.
- `answer_undelivered` names an answer that no run will ever read, once it has waited a day.
- A report that nobody has owned for a week becomes an `unowned-report` card and no health event: it
  needs somebody to choose an owner, not a count.

`web/pending/owed.py` handles both cards. An obligation is marked done, dropped or kept; a report is
routed to a routine or closed.

### What a routine holds

An hourly look (`daemon/watches/data_held.py`) measures every routine's and conversation's own directory
and the scratch folders of its runs. `data_heavy` names one that holds more than its bar (10 GB, or 5% of
its filesystem where that is less), once a day while it does, with `bytes`, `bar` and its largest parts.
Nothing is removed, and a routine that could not be measured is unknown, never heavy
([sandboxing](sandboxing.md)).

### Wrong turns

A wrong turn is a reply that arrived whole and was wrong: the engine rejected it, corrected the model
and asked again. The run went on, so it is not blocked work. `wrong_turn_detected`
(`engine/loop/wrongturn.py`) is filed with one of six reasons:

| `reason` | meaning |
|---|---|
| `schema_rejected` | the action was unparseable, invalid, or refused by a check |
| `repeat_invalid` | the same invalid reply again, or a rejection this run had already earned |
| `attempts_exhausted` | every attempt spent and no action accepted; the run ends |
| `action_repeat` | the same valid action landed for the third time in a row |
| `action_cycle` | two to four actions taking turns, with unchanged results |
| `varied_failures` | three different calls of one kind failing in a row; `shell` is exempt |

A row also has `turn`, `streak`, `model`, `effort`, and `action_line`: the rejected action on one line,
screened for credentials, capped at 200 characters, when the reply held an action at all. Where the
action was longer, `action_evidence` carries its END, screened and bounded — because the evidence a
refusal turns on is routinely past that cap (what an `ask_user` card is missing lives AFTER its
options), and the rejected attempt survives nowhere else: the transcript keeps the corrected retry, and
retention eventually deletes the run directory altogether. The LINE stays short on purpose — it is what
a reminder regex and a rule trigger are matched against, so widening it would change what every stored
specimen offers a future pattern. `wire_schema` says whether the provider
enforced the schema on that attempt. Failures with and without enforcement are not comparable, and an
absent value means it was not measured. The event changes nothing about the run; it is a measurement.

`GET /api/health/wrong-turns?days=<n>` and the **Wrong turns** panel on Stats fold the rows by cause
(`readmodels/health/wrong_turns.py`): the detail with its numbers and quoted values masked, so the same
mistake in two routines is one row and one fix. Read it by reason, not by total. One `schema_rejected`
costs one extra attempt; many `attempts_exhausted` on one routine mean its model cannot hold the schema
for that work. An `attempts_exhausted` row whose run was later corrected no longer counts.

The parsed stream is memoized on the file. The window is cut and the rows are folded at each request,
because the window moves with the clock while the file stands still.

## Execution claims a run makes about itself (`readmodels/claims/audit`)

A run writes `say` and `note` before any observation of what it describes exists, so that prose is not
evidence. `audit.audit(run_dir)` sets each effect the prose claims beside the run's own records and gives
one of three verdicts:

- **supported**: a recorded call of that channel, at or before the claiming turn, together with its
  outcome, and that outcome did not fail. One recorded pair supports one claim.
- **unsupported**: no such pair, in a channel the engine records in full (file, report and question
  effects); or, in any channel, the send it rests on was refused by its transport.
- **uncovered**: a channel an effect can also take outside these records (a message, an image, a
  search), with no recorded attempt that settles it.

A message claim is judged per attempt (`readmodels/claims/transport.py`): only a call whose verb is a send
counts, and its own outcome says whether it was delivered or refused.

A missing record is evidence about the records and not about the world, so this reading never says an
effect did not happen. The payload's `coverage` names the channels it settles. `rejections` lists every
refused action in order, and `records` says how much was read, so an empty result cannot be mistaken for
a reader that parsed nothing. A quote is clipped and screened for credentials, and a call's arguments are
never served. The scope is one run's own transcript; a child run is audited on its own.

## The claim judge's own record (Stats tab → Judge evals)

The claim verifier checks what a finish marks as `met`
([docs/architecture.md](architecture.md), "Checking the claims"). Its own objections are kept and
labelled by a person, so a judge model can be measured before it is used.

| step | how |
|---|---|
| gather | `rsched judge-evals collect` adds past objections to `.control/judge-evals/` |
| label | the **Judge evals** panel (`GET /api/judge-evals`, `POST /api/judge-evals/label`): the judge was right, the run was right, or unclear |
| score | `rsched judge-evals score [--model NAME]` asks a model the labelled cases again and records its agreement |
| sample | `rsched judge-evals sample [--n N] [--seed SEED]` asks it some cases again and records nothing |

A model passes when it agrees with the person on at least 80% of the cases labelled for one side, over
at least 10 of them (`measures/judgeevals.py`). The reading is the operator's alone: a case quotes another
run's record, so the routine token is refused (`web/auth.ROUTINE_TOKEN_DENIED_READS`).

## Disuse: `rsched census`

The readings above ask whether a feature works. This one asks whether anything uses it:

```bash
uv run rsched census [--days 60] [--json]
```

It reads the retained transcripts, the health stream and every `routine.yaml`, conversations' and
background tasks' included, and changes nothing. For each name it prints a count and the number of
distinct subjects: action kinds, side fields, config keys, capability values and health events. Every
vocabulary except the capability values also gets its **never used** list.

An alias kind (`engine/actions/kindaliases.py`) is recorded as the util call it stands for. Its event
carries `spelled: <alias>`, and the census counts it under both names.

Run it before adding to a feature. A feature at zero is a candidate for removal, which the operator
decides.
