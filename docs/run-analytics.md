# Run analytics: measuring changes, recipe-version health, per-util stats & prompt-cache health

The scheduler improves its routines through use — the routine-improver edits recipes
directly. Two measurement layers close that loop: every run is attributed to the **recipe
version** that produced it, and every util call is counted by **outcome**. Both survive
run-dir retention because they ride the durable workflow-usage stream
(`~/routines/.control/workflow-usage.jsonl`).

That stream holds one record per LEG, not per run: a continued or resumed run appends another
record under the same `run_id`. A leg's spend (`tokens`, `cached_in`, `cache_write`, `volume`,
`cost`, `notional_cost`) and `compression` tally are its own,
while `turns`, `utils`, `referrals` and `asks_deferred` are the run's running totals (a resumed
leg's boot reseeds them). Every reader below therefore counts RUNS —
`readmodels/usage_stream.usage_runs`, the stream folded once per change: the per-leg fields
summed, the running totals read from the newest leg. Summed leg by leg, a conversation answering
ten replies with one util call each read as 55 calls.

A third layer measures what a run COSTS rather than what it did: prompt-cache health, the
one reading that separates carrying context cheaply from paying for it twice. A fourth measures
what an efficiency mechanism RETURNS — lossless output compression, per routine, on that same
durable stream.

And one layer is not about the process at all: a routine's **outcome** — what it exists to
produce for its principal, measured every run against what it cost ([Outcomes](#outcomes-what-a-routine-exists-to-produce)).
Every other layer here can read healthy while a routine produces nothing.

A fifth measures the runs that never happened. Work the fleet owed and did not do leaves no
run behind, so it leaves nothing on any of the four layers above; the health stream is where
it lands, and [Blocked work](#blocked-work-apihealthblocked) is where it is read.

## Completed budget windows

A root task or recipe-edit finish freezes its active window before post-run review and closeout.
The finish event's `budget_window` and `status.json`'s `budgets.finished_window` carry the
leg's own kind and verdict, turn base and effective ceilings, wall ceiling and active seconds,
and the resource and limit that armed the reserved finish, if it was armed. The stop limit uses
the budget meter's units (including minutes for a wall-clock stop). An explicit null wall
ceiling means unlimited. This is not the cumulative elapsed time or the run's original task
verdict after an edit. A resume carries the measured record into the bounded `budgets.legs`
view; each finish event keeps its record for the life of the transcript. Older or interrupted
windows without a finish snapshot stay unknown; neither the current config nor wall time left
can reconstruct them.

## Recipe versions

A routine's recipe is `main.md` + `stages/` + `tuning.yaml` — exactly the
file set runs may never write (the routine-improver's fs_write_root is the one unlock).
Its **version** is the last git commit that touched any of those files, NOT the dir's
HEAD: the engine autocommits state and outputs at the end of every run, so HEAD moves
constantly while the recipe stays put.

At run start the engine stamps the current recipe commit into the run
(`rsched/library/recipe_versions.py`):

- If recipe files are **dirty** (the improver edited them since the last run; nothing
  commits a target dir until its own next run), they are first committed as a
  recipe-only `recipe: pre-run snapshot` — so every recipe version is a real, revertable
  commit, cleanly separated from state noise.
- The commit lands in `status.json` (`recipe_commit`) and in the run's workflow-usage
  record. Conversations and other unversioned dirs stamp `null` — they have no recipe
  history by design.
- Beside it the record carries `library_commit`, the LIBRARY's HEAD as of the run's END
  (depth 0 only, one read per run). A rule revision reaches every holder at once and moves no
  recipe version, so it is the only thing that dates the change the trend below reacts to.
- And a `fingerprint` (depth 0, engine/finish/runrecord.py): the engine release, the main model by
  catalog name and by provider id (`model_id`) with its effort, the deliberation level, a hash of
  the behaviour-relevant config, a hash per held rule.

## The health view (Changes → a routine → Recipe health)

How a routine's recipe versions have done is DEVELOPMENT information, so it lives in the
routine's development view (`#/changes/<slug>`, rail group *Develop*), not on the production
routine page — which keeps one line pointing there (see [the console](#in-the-console-production-and-development-apart)).

`rsched/measures/run_health.py` buckets the routine's depth-0 usage records — its OWN, never an
archived routine's that held the slug before it (`incarnations.live_runs`) — by recipe version:
runs, ok/partial/failed/aborted, fail rate, median turns and tokens, the median PROCESS-OVERHEAD
share of that version's runs (`overhead_median` / `overhead_runs`, read against the fleet bar the
payload serves as `overhead_threshold` — see [Process overhead](#process-overhead-does-a-run-go-to-its-task)), and
deferred-question churn (`asks_deferred` — decisions the runs threw over the wall: a
deferred ask, or a blocking ask that timed out / was parked / died with an abort).

The overhead median is folded through `overhead_reading`'s OWN admission, not a second rule of
this read model's: an unmeasured run and a run too short to be evidence are left out, so a
version with nothing to report carries `null` rather than a 0 — which is the BEST possible share
and would render the unmeasured version as the healthiest one.

Records that predate the stamp are attributed **by date** — the newest recipe commit not
after the run — and shown as `date-mapped`: pre-stamp recipe edits were only committed at
the NEXT run's end, so date attribution can be off by one run around old changes. Honest,
not exact.

### The regression flag

A deterministic heuristic — plain thresholds, no statistics libraries — compares the runs
just after the newest recipe change with the runs just before it
(`measures/regression.py`, `regression_flag`):

| constant | value | reason |
|---|---|---|
| `REGRESSION_WINDOW` | 5 | ≈ a week of a daily routine; one flaky run is only 20% of the sample. MEASURED 2026-11-07: the noise band barely moves with the window (volume-ratio p95 2.48 / 2.51 / 2.59 at 3 / 5 / 7, turns 1.82 / 1.79 / 1.83; false flags 7.5% / 9.3% / 8.4%) — a wider window buys no quiet |
| `MIN_RUNS` | 3 | fewer runs on either side is a coin flip. MEASURED 2026-11-07, and load-bearing: at a window of 2 ONE failure is a fail-rate delta of 0.5 and clears `FAIL_RATE_JUMP` by itself, while at 3 it is 0.333 and does not — this floor is what stops a single flaky run being a regression. Ordinary tails widen there too (turns max 5.0→6.98×, volume 8.29→10.14×) |
| `FAIL_RATE_JUMP` | +0.4 | one extra failure in 5 (+0.2) is flake; two is a pattern. MEASURED 2026-11-07: ordinary 5-vs-5 deltas run median 0.0, p90 0.2, p95 0.2, p99 0.4, max 0.6 — so +0.4 sits at the **p99** and flags 40 of 1,412 unchanged windows (2.8%). It is the only value distinct from 0.2, since a 5-run fail rate moves in 0.2 steps: 0.3 flags the same 40, 0.2 flags 201 (14.2%) |
| `BALLOON_RATIO` | 2.7× | median turns/volume growth that marks real ballooning — the MEASURED p95 of adjacent-window variation on this instance (1063 adjacent 5-vs-5 windows of tokens, 2026-10-13: median 1.04, p75 1.38, p90 2.09, p95 2.73, max 7.16; re-measured on VOLUME 2026-10-17 over 740 windows: median 1.10, p90 2.04, p95 2.51, max 5.76; CONFIRMED 2026-11-07 over 1,110 windows: median 1.09, p75 1.40, p90 1.99, p95 2.51, max 5.88 — unmoved in three weeks), not a guess |
| `TURNS_FLOOR` / `VOLUME_FLOOR` | +5 / +2M | absolute floors so a 2→3-turn routine's ratio never flags noise. MEASURED 2026-11-07, and they are NOT alike: `TURNS_FLOOR` is **inert** — every candidate from 3 to 13 flags the same 4 of 1,412 unchanged windows, because no pair clears 2.7× turns with a delta under 13 (ordinary \|delta\| median 13), so the ratio decides turns alone today. `VOLUME_FLOOR` is load-bearing: 1M flags 98 windows, 2M 94, 3M 87, 5M 71, 10M 43, it is still the median absolute adjacent change (2,217,034 over 1,110 windows, against D181's 2,179,949 over 740) — and it is the WHOLE decision for the 66 windows whose before half has no volume reading, where growth from nothing satisfies any ratio |

**When these numbers should be re-measured.** They are a snapshot of one instance's variation, and
the instance changes: re-run the measurement when the fleet's size changes materially (227 actors
on 2026-11-07, 210 when D181 first measured), when the engine changes what a run COSTS (the
tokens → volume move of 2026-10-17 shifted the whole band and forced a re-measurement), or
annually, whichever comes first. The harness is `scheduler-builder`'s `scripts/regression_constants`,
which builds the window pairs with `measures/regression.py`'s OWN helpers inside the tree being measured, so a
figure can never disagree with the code it is about; it prints the distribution, the threshold
sweep and the false-flag rate of the live constants, and it decides nothing. Which percentile a
constant should sit at is the operator's call — he chose the p95 for `BALLOON_RATIO` on 2026-10-15.
What must not happen is 2.7 becoming the new 1.5 by sitting still.

The cost half reads VOLUME — the whole context the model processed (below, "What a run
costs") — not `tokens`, which leaves the prompt cache out: a routine re-reading a 400k prefix
every turn never ballooned by tokens. A run the stream could not measure (`volume: null`) is no
reading, never a zero.

`partial` (budget-stopped) counts as not-ok: a recipe change that makes runs blow their
budgets IS a degradation. The flag renders as a banner in the routine's development view
naming the commit and the numbers behind each reason, and the production routine page's one
development line turns SUMMONS and says `recipe regression flagged` (`run_health.recipe_regression`,
read through `GET /api/changes/{slug}/summary`). **Flag-first**: nothing reverts automatically.

### The time-window trend

The same thresholds, applied a second way: the last `REGRESSION_WINDOW` depth-0 runs against
the `REGRESSION_WINDOW` before them, whatever recipe produced either side
(`measures/regression.py`, `recent_trend`; payload key `trend`).

The version-keyed flag above cannot see the most expensive kind of regression there is. Its
buckets key on `recipe_commit`, so it moves only when THIS routine's recipe moves — and a
library RULE revision reaches every holder at once without touching a single recipe
(`error-recovery` reached 30 routines on 2026-09-16, `web-research` 136 on 09-18,
`independent-verification` 34 on 09-21). Measured: self-audit's weekly medians went 49,409
tokens / 146 turns / 87% ok (w36) to 338,024 / 158 / 43% (w37) and back to 95,782 / 289 / 69%
(w39), with no recipe change under any of it — so `versions` held one bucket, `regression`
never evaluated, and nothing on the instance said a word.

One heuristic, two keys, deliberately: a reader comparing the two reads a difference in WHAT
changed, never in how it was judged. `trend` needs no git history at all, so a conversation
gets one too.

The trend is also PUSHED, not only served: the engine evaluates it at run end, once this run's
own record has landed, and emits `cost_trend_degraded` while it is flagged
(`engine/loop/runend.py`, carrying the window and both sides' medians and fail rates
as structured fields). A payload nobody opens is a reading nobody has — the nightly audit reads
the health stream, so that is where a regression this size has to appear.

And a person reads it on the Stats page's **Cost regressions** panel (operator decision #9,
2026-11-21): `readmodels/costs/regressions.py` behind `GET /api/health/cost-regressions?days=<n>`
(default 30) folds the stream to the NEWEST finding per subject — a routine, or the empty subject
a `host` verdict carries, shown as "the host" with the routine it was detected on — and serves its
attribution (`scope`, how many comparable routines degraded, the detail that leads with the
attribution sentence) beside the before → after medians. Each row links to that routine's
development view (`#/changes/<slug>`), whose Per-run cost panel says what was compared. It sits
in the Develop group and not on Blocked work: a regression is how the fleet is changing, not
work that was due and did not happen.

#### What a run of it actually costs — the per-run profile

The trend above answers "has it got worse" as a boolean plus two medians inside a `reasons`
string. It does not answer the figure a budget is set in: **what does one run of this routine
cost**. Nothing did — `spend.monthly_spend` rolls spend up per calendar MONTH (30 runs of a
daily routine averaged into one cell) and `usage.aggregate` slices the fleet. So the routine
page could report a routine had ballooned without ever reporting its per-run cost.

`readmodels/costs/per_run.cost_profile(routines_home, slug)` is that reading, and it is a
READER ONLY — it introduces no cost quantity of its own. The runs are `usage_stream.usage_runs`
(legs folded once), the incarnation filter is `incarnations.live_runs`, the quantity is
`volume` and `notional_cost` exactly as `usage_stream.spend` defines them, and the verdict under
`trend` is `recent_trend` called and passed through VERBATIM, over the same window pair — so
the profile and the routine page can never disagree about whether a routine is flagged
(`tests/test_cost_profile.py::test_median_agrees_with_the_flags_median` pins the medians
together). Shape: `{slug, runs, typical, baseline, recent, trend, mixed_accounting, integrity}`,
where `typical` is the median over EVERY run and `baseline`/`recent` are the compared windows
with their `runs_detail`.

**It also reports whether its own figures can be trusted.** Until 0.494.0 a run that spawned
children under-reported its tree by up to 40% (R3112, two causes, both closed:
`history.prior_usage` rebuilt a resumed leg's cumulative base without summing `child_end`, so
children collected in an earlier leg vanished at the resume boundary; an orphaned child's spend
was written as `usage: {}` with the real figure left in `sub/<n>/transcript.jsonl`). Runs from
0.494.0 on are sound, but **the stream on disk still carries the older understated rows**, and
a 5-run window straddling the fix compares two different quantities — reported as one median it
reads as a cost improvement nobody made. Detection is therefore ARITHMETIC, not a hard-coded
release date (which would be wrong on every other instance and unfalsifiable here): a parent's
usage folds its children in and a child reports under `<parent>#sub<n>` at depth > 0, so a
depth-0 run reporting LESS volume than its own child rows sum to is understated whatever wrote
it (`readmodels/costs/accounting.py`; `UNDERSTATEMENT_SLACK` = 2% keeps rounding out of it; the
measured R3112 case was 40%).
`integrity` counts those runs and says so in prose; `mixed_accounting` names the side —
`["baseline"]`, `["recent"]`, or both — whose rows are contaminated. **A consumer that renders
these medians without reading `mixed_accounting` is rendering a mixture as one quantity.**

**Where it is read.** `GET /api/changes/<slug>/cost` serves the profile (`web/fleet/api_changes.py`,
behind the same `_routine_home` guard as that view's other per-routine read models — a 404 for
an unknown slug), and the **Per-run cost** panel of a routine's DEVELOPMENT view renders it at
`#/changes/<slug>`, directly under Outcome: what the routine produces, then what a run of it
costs to produce (`static/components/cost-panel.js`, styled in `static/dev.css`). It shows the
`typical` figure with the run count behind it, the `baseline`/`recent` pair as the two rows the
trend flag compares, and the flag's own `reasons` when it fired.

The integrity verdict is rendered, not dropped: `integrity.detail` is printed VERBATIM, an
understated history raises a `panel warn` saying the figures span two different quantities, and
every window named in `mixed_accounting` carries a "· mixed" mark in the warn tone *beside its own
median* — the sound side is deliberately left unmarked, because the mark names a side rather than
disclaiming the panel. A flagged trend across that boundary says in words that part of the fall or
rise is the 0.494.0 accounting fix. `tests/ui/test_cost_panel.py` loads the page and asserts each
of those elements is present before asserting what it says, and reads the mark's computed colour
against a `var(--warn)` probe so the rule is proven to reach the class;
`tests/test_api_cost_profile.py` pins the route, including that a MIXED window is served as mixed.

#### Whose regression is it — attribution before the finding names anyone

The reading above says a routine's window got worse. It does NOT say why, and the alarm
asserted an answer anyway: every flagged window was filed as THAT ROUTINE's regression. On
2026-09-27/28 a host-wide condition degraded everything that ran, and the stream carried three
findings naming three routines for one problem with the box
(`llmsectest-weekday:20260927-060004`, `library-sync:20260928-000003`, F574, F568).

So before the finding names anyone, the same window is read across the fleet
(`readmodels/trend_attribution.attribute`): every OTHER routine with at least `MIN_RUNS` runs
inside the subject's calendar span and `MIN_RUNS` before it is judged by `regression_flag`
against its own baseline — one heuristic, the same thresholds, two subjects. Three verdicts,
carried on the row as `scope`:

| `scope` | when | what the row says, and who it names |
|---|---|---|
| `host` | ≥ `HOST_MIN_PEERS` (3) comparable routines **and** a strict majority (> `HOST_SHARE` = 0.5) degraded with it | leads `host-wide: … a condition of the host, not one routine's regression`; carries **no** `routine`, and `detected_on` names where it was read |
| `routine` | ≥ 3 comparable routines and no majority | the reading, then `…so this degradation is this routine's own` — the routine is named, as before |
| `unattributable` | fewer than 3 comparable routines ran the window | the reading, then `cannot attribute: only N other routines had comparable runs …` — filed under the routine, with no claim about its cause |

`HOST_SHARE` is a **strict** majority because it was measured, not guessed: over this
instance's own stream (2026-10-21 — 1,738 folded depth-0 runs, 217 actors, 134 moments where
the trend flagged) the share of comparable routines degrading alongside a flagged one ran
median 0.11, p90 0.36, p95 0.40, **max 0.50**. Exactly half has happened once; more than half
never has, so the rule reclassifies none of this instance's real history as a host condition.
7 of those 134 moments (5.2%) had fewer than three comparable routines — the unattributable
case, and the 2026-09-27/28 firings are themselves in it: exactly one other routine had
comparable runs those nights, so an honest "cannot attribute, 1 other routine in the window"
is what the row now says.

An empty `routine` on a host row is `backup_stale`'s idiom for an instance fact — and it is
also what collapses the three rows into one, since the 12-hour cooldown below keys on
(event, routine) and every host row shares that empty key whichever routine's run detected it.
A degradation is reported under all three verdicts: what attribution changes is who is named
and what the sentence claims, never whether the reading appears.

It is pushed at most ONCE PER (event, routine) PER 12 HOURS, because a run END is not a run:
a resumed run finishes once per resume, so one `llmsectest-weekday` run filed 26 of these over
5h36m and the next day's filed 22 — 173 of the live stream's 1,289 rows for a condition only 80
runs had produced. Deduping the payload cannot collapse them: each finish appends its own usage
row, which shifts the 5-run window the trend is read over, so those 22 rows carried six
distinct `detail` strings. The suppression is on the clock instead, in `log_health_event`
itself (`health.vocab.REPEAT_COOLDOWN_HOURS`, which also governs `cache_read_degraded`), so no
call site can forget it; it is the `watches/backup`/`tickguard` idiom, read back from the stream
rather than latched in memory because a run-end writer has no long-lived object. 12 hours was
measured against the real stream: it collapses that worst run from 26 rows to 1 and reaches the
same 80 rows a per-run latch would, while swallowing the first row of only 2 of 80 runs (24
hours swallows 19 — a routine firing twice a day would lose its second reading). Only a
STANDING CONDITION is governed this way: an incident, a refusal or a cap that happened twice is
two facts, and nothing in `health.vocab.BLOCKED_EVENTS` may ever be cooled down, since the
console's blocked-fleet fold counts those rows.

### How a partial finish ended

`endings` (same payload) counts this routine's last week of `budget_exhausted` and
`run_partial` health events. Both land in the usage stream as `partial`, so a routine that
outgrew its ceiling and one that keeps finding a source down read identically there;
only the health stream says which budget forced a finish, and `last_detail` names it.

A third count, `corrected`, is the legs that ended in one of those two and whose RUN was then
resumed and finished `ok` (`rsched/health/correction.py`, F637/F703). The health stream is
append-only, so before this a resumed-to-ok run said "failed" there forever while its own
status.json, its result.md and the usage stream's newest-leg fold all said `ok` — two surfaces
permanently disagreeing about the same run. An `ok` finish now files a `run_corrected` event
carrying `superseded`, the event names it resolves, and both folds read it: a superseded row
leaves the blocked-work surface, and a `lane_chain_stopped` whose `stopped_by` member run was
corrected KEEPS its row (those members really did not run) with its not-ok verdict marked
superseded. The originals are never edited — a correction supersedes, it does not erase.

### One-click roll-back

`POST /api/routines/{slug}/recipe/revert {commit}` restores the recipe files to their
state just before that commit and commits only those paths — `routine.yaml` (the user's
config) and `state/` are never touched. The revert commit is itself the next recipe
version, so health tracking continues seamlessly. Made while a run is active, the revert
is queued and applied when the run ends (D78-A, `pending_edits`), like a recipe file edit.

## Measuring changes (`/api/changes`, Develop → Changes)

The recipe-health flag above sees one kind of change (the recipe) through four coarse signals
(status, turns, volume, deferred asks). Every change that can alter what a routine does is now
measured, from the runs themselves, with nothing declared:

- **What made a run.** Every depth-0 usage record carries a `fingerprint` (`engine/finish/runrecord.py`):
  the engine release, the main model by catalog name and by provider id (`model_id`) and its
  effort, the deliberation level, a short hash of the behaviour-relevant config, a short hash of
  each held rule's text. The recipe and library commits ride the record already. The config hash covers an ALLOWLIST
  (`runrecord.BEHAVIOUR`: models, connections, machines, grants, budgets, permissions, shared
  reminders, capabilities, read and write roots, the ladder); every other field is listed in
  `runrecord.NOT_BEHAVIOUR` — who the routine is, WHEN it runs (cron, zone, triggers, gate, off
  switch), retention, `improve`, and what is measured as its own component (deliberation, rules,
  tuning — part of the recipe). `tests/test_runrecord.py` fails on a field in neither
  set: 0.398.0 excluded YAML keys rather than field names, so every cron edit read as a behaviour
  change.
- **How it went.** Beside it, `quality`: the accounting lines owed, met, unmet and not due
  (Done-when lines and goals), stages skipped, claims the verifier challenged and the ones that
  stood disputed, actions a caution held, schema retries, the person's interventions while the run
  worked, wall time, cache reads and writes — and `frictions`, what went WRONG by signature
  (`measures/frictions.py`, counted from the run's own transcript at its end; below), and
  `prompt_chars`, the always-on system prompt's size per section (`composer.system_sections`:
  harness, schema, example, workflow, capabilities, digest, …). Run-cumulative
  (reseeded on a resume), so the fold keeps the newest leg's values.

A routine's input differs from run to run, so no run's OUTPUT is scored. What stays comparable is
the process: the same routine answering for the same Done when should be about as correct, as
complete and as cheap from one run to the next. `measures/changes/signals.py` reads fifteen
signals per run in three dimensions — CORRECTNESS (failed or aborted, claims challenged and
disputed, holds, failed util calls), COMPLETENESS (owed lines met, lines unmet, partial finishes,
stages skipped) and EFFECTIVENESS (median volume, turns and minutes, interventions, schema
retries, cache read share) — each with a direction and a noise threshold (a median also needs an
absolute floor, so a 2→3-turn routine never reads as 50% worse).

A signal compares only runs it was COUNTED the same way in (`signals.COUNTED_SINCE`):
when a release changes what a signal counts — the ruler, not the routine — its entry moves, and
runs before it have no reading for that signal. 0.369.0 had the claim verifier check every
Done-when `met`, 0.370.2 on every endpoint, 0.366.10 counted a stage the run wrote into its
phase cursor as entered (`stages_skipped`), and 0.371.1 stopped a resumed run repeating a hold, an
assist or a challenge — the fleet's challenged claims went from 0.03 a run to 1.2 overnight on
2026-09-30, which read as every change of that day making the fleet less correct.

`measures/changes/keys.py` reads each run's behaviour key (recipe, config, model, `model_id`,
effort, deliberation, a rule's text) and `measures/changes/effects.py` finds the
CHANGES (a fleet-wide fold, recomputed by the daemon in a thread after every burst of run
events — `readmodels/warmer.py` — so a routine page's development line finds it warm instead
of paying for it): boundaries between consecutive runs whose keys differ. The up to five runs before and
after, each side only runs of one key, are judged signal by signal, each dimension
`better`/`worse`/`mixed`/`same`, and the change gets one verdict — `improved`, `regressed`,
`mixed`, `no effect`, `measuring` (the newest change, still collecting runs) or `too few runs`
(another change came first; a routine whose recipe changes every run cannot be said to have
improved, and saying so is the finding — on this instance's history, 96% of all routine changes).

### The moment test

The rate verdict needs three runs of ONE key on each side, and most changes never get them. Every
change therefore also carries a second reading that needs far fewer, taken from Harness²
(arXiv 2610.14224): a failure that REPEATED before an edit is a real property of the harness, and
the edit is judged by whether THAT failure came back, not by whether an average moved
(`measures/changes/moment.py`, the `frictions` field of every change).

- **Signatures** (`measures/frictions.py`) name a failure the same way in every run of every
  routine, read from events the engine already writes: `schema`, `script:<name>` and
  `util:<name>` (a non-zero exit), `edit_miss`, `read_miss`, `memory_cap` (retained transcripts only — the note size no longer refuses), `refused:<kind>`,
  `deferral:<rung>` (the finish-gate rung that set the finish aside), `budget:<resource>` (from
  the `budget` key the reserved-turn injection now carries) and `unmet:d<n>` (the final
  accounting). A `shell` exit, an endpoint error and a refusal are not signatures — grep's "no
  match", and the transport failing, which no change to a routine addresses — nor is a goal,
  which never recurs. A run is counted once per signature, however often it hit it.
- **The verdict.** A signature carried by at least two of the runs before the change is CHRONIC;
  after it, it is `fixed` (in no run) or `persists`; one in no run before and two after was
  `introduced`. Two runs a side are enough to say it (`status: judged`); fewer reads `measuring`
  (the newest change) or `too few runs`.
- **Confounded, said out loud.** Where a change's own segment is too short, its window reaches
  across the neighbouring change until it has its two runs, and names each one crossed in
  `confounded` — the reading then belongs to those changes together, and the page marks it ⚠.
- **Aims.** A recipe commit may carry `Addresses: <signature>[, …]` on its own line. Each named
  signature is judged on its own: `fixed`, `persists`, or `unfounded` when the runs before the
  change never repeated it ("an edit that cannot name the moment is speculation"). An unreadable
  commit range leaves `aims` null — unknown, never "none declared".
- **Unknown is not clean.** A run with no `frictions` (recorded before 0.454.0 and not
  backfilled, or no transcript to read) is left out of both sides. A one-shot boot backfill
  counted every run whose transcript retention kept, on its newest leg.

What reaches MANY routines at once is judged across them, POOLED (`measures/changes/fleet.py`):
each routine adds the runs on either side of its boundary that carry its own key unchanged, its
cost signals divided by its own median (`signals.normalized` — a routine of a million
tokens and one of ten thousand weigh alike), and the pool is judged like one routine's windows on
the `POOLED` signals (no absolute floors: they mean nothing on a ratio).

- **Engine releases** (`releases`, every one, newest first) are not part of a routine's key —
  several land a day, and as a key they would cut every history into windows too short to judge.
  A routine whose own key ALSO changed at the run that first ran the release is `confounded` and
  left out; `smeared` is the median number of OTHER releases inside the pooled windows (0 judges
  the release alone). A release inside a routine change's windows is named beside that change
  (`engines`).
- **Model and rule changes** (`fleet`, one row per kind · name · from → to) carry each routine's
  own verdict, and a verdict pooled over the routines where this was the ONLY change at that run
  (`alone`) — a library migration that rewrote thirty rules at once otherwise handed each of them
  the whole batch's verdict. Where it also changed together with other things, `together` is the
  batch's pooled reading, labelled as the batch.
- **The fleet week by week** (`timeline`, `measures/changes/timeline.py`) reads the stretch a
  release verdict smears over: per ISO week, every routine counted once, cost signals against the
  routine's own median, rates as they are; the week's releases, its models by `model_id`, and how
  many of its runs were rebuilt or carry no quality. A routine's own weeks
  (`effects.routine_timeline`) ride `GET /api/changes/{slug}`.
- **May this recipe be edited again yet?** (`evaluable`, on `GET /api/changes/{slug}`) — the
  question a proposer has to answer before it edits, and until now nothing answered it. The
  median recipe version gets two runs, and only 14% of recipe changes had `MIN_RUNS` on both
  sides, so most changes can never be judged at all: an editor that re-edits before the previous
  edit has runs destroys its own evidence. The reading is `{recipe_commit, runs_on_recipe,
  min_runs, evaluable, newest_change}`. It counts runs whose `recipe_commit` is the one the
  routine's git history CURRENTLY names — deliberately not the newest change's `runs_after`,
  which is the right figure for judging that change and the wrong one here: a change is a
  boundary in the whole behaviour key, so a model switch or a rule revision opens a new window
  while the recipe stands unedited, and reading `runs_after` would report a freshly measured
  recipe as unmeasured. Both figures are served, so the confounder is visible rather than chosen
  for the caller. A routine whose current recipe commit cannot be identified (no git history)
  reads `evaluable: false` — an editor that cannot tell which version it is looking at has no
  evidence either way. Flag-first like everything else here: nothing refuses an edit. Whether
  the bar moves anything is read on the Weeks strip's `recipes judged` series — and why it
  cannot yet, in docs/limits.md.

### The change contract — what the proposer PROMISED

The two readings above judge a change on signals it never named. A change made to fix ONE thing —
a Done-when line left unmet, a health event that kept firing, one cost signal — is not checked
against that thing: its verdict reads `improved` because the run got cheaper, or `too few runs`
because the recipe moved again. So a proposer that changes behaviour writes an `expect` CONTRACT
beside the change, BEFORE the evidence exists (`rsched/changecontracts.py`, appended to the
routine's own `state/changes.jsonl`): `{change, component, targets, direction, runs, rollback}` —
which change, which part it touched, the signature it expects to move, which way, how many runs
on the changed key it wants before anyone judges the claim, and the commit to go back to.

- **A target names a signature that already exists**, so no contract can aim at something no run
  records: `friction:<signature>` (the moment test's own vocabulary, by the one regex that reads
  an `Addresses:` line), `health:<event>` (`health.vocab.EVENTS`) or `signal:<name>` (the fifteen
  judged signals). `changecontracts.problem` is the ONE validator and REFUSES rather than
  guesses — a mistyped target would otherwise score `underexposed` for ever, which is
  indistinguishable from an honest claim still waiting for its runs.
- **The scoring** (`measures/changes/contracts.py`, `score(routines_home, slug)`) reads each
  target per run — did the run carry that friction, did the health stream file that event for it,
  what was its value for that signal — over the runs BEFORE the contract's stamp and the runs of
  the CHANGED KEY after it (the behaviour-key segment the first run after it falls in: "N runs on
  the changed key", not "the next N runs"). Per target: `confirmed` (moved the way the contract
  said), `no_effect` (not past its threshold), `regressed` (moved the other way — the only
  verdict that argues for the `rollback` commit), `underexposed` (too few runs on the key yet, or
  a side with no reading). The contract's own verdict is its worst target, and `general` carries
  the rate verdict of the change it sits on, so the targeted reading is never read alone.
- **What "moved" means is not re-invented**: a signal target goes through
  `signals.compare` and is folded by `signals.aggregate`, the same calibrated
  thresholds and medians the general verdict runs on, so the two cannot disagree about whether a
  number moved at all. A friction or health target is a share of its side's runs, and half of
  them is the floor — with the two runs a side these claims are written for, one run's worth of
  difference is the smallest reading that is not a single run's slip.
- **A known bound.** A target whose vocabulary entry is younger than the runs before the contract
  reads zero on that side rather than unknown, so a contract about a brand-new event reads
  `confirmed` against a before-side of zeros; only a contract written after the signature existed
  is evidence. Unknown is never clean, as in the moment test: a run with no recorded frictions is
  counted on neither side. Flag-first — nothing here reverts, proposes or refuses anything.
- **Who writes one, and what reads it back.** routine-improver files one per visit edit aimed at
  a recorded signature (its own `scripts/contract.py`, through `write_contract`), naming in
  `items` the ledger ids the edit closes. Its outcome review reads `contracts` on the same
  `GET /api/changes/<slug>` it already reads before editing, so a `no_effect` or `regressed`
  contract is the rejected-edit record the next visit sees. An item a contract names whose
  signature came back reads `recurred` on the Items page (docs/items.md).

`measures/changes/model_fit.py` groups one routine's runs by what served them (model, `model_id`, effort,
deliberation) on the same signals — the table the config-optimizer reads to judge whether a model
is overkill or not enough: one routine's runs on one model say nothing about another.

A slug names a routine only for a while: archiving moves its dir to `.archive/<slug>-<run_ts>` and
frees the slug for a new routine (`do-my-taxes` and `steward-hub-maintainer` were each archived and
created again). Runs are grouped by INCARNATION (`fleet/incarnations.py`) — a run belongs to
the first archive stamped after it started, else to the live routine — so the per-routine changes
are the live routines' alone, while releases, the fleet roll-up and the timeline count the
archived ones too (`archived` names them): a routine that is gone still ran on those releases.
Every reader that compares or sums one routine's runs keys them the same way
(`incarnations.resolver` / `live_runs`): recipe health and its time trend, the run-end
`cost_trend_degraded` check, and the Stats tab's per-routine spend and
compression rows, where an archived routine is a row of its own under its archive's name.

Flag-first: nothing reverts or proposes on its own.

### History before the record

The record began with 0.398.0 (2026-10-08); the measurement reaches back to the usage stream's
first run (2026-07-12), because a one-shot boot migration REBUILT every earlier run's fingerprint
and quality from what the instance still holds. That migration and the two readers it needed
(the instance's own git history, and what a past run's files say about it) were **honoured and
deleted on 2026-11-12**, as their own markers said they would be: it ran on 2026-10-08 over
1,331 runs, recovering quality for 967 of them, and
`.control/migrations/run-records.json` holds both what it wrote and what it could not recover.
The records stand; nothing re-derives them, so the table below describes how they were BUILT
rather than a path any boot still walks. As of the instant each run STARTED:

| component | rebuilt from | unknown when |
|---|---|---|
| engine | `main`'s REFLOG — when the branch moved, not when a commit was written | before the reflog |
| config, rules held, deliberation, named model | the routine's `routine.yaml` + `tuning.yaml` as committed then, loaded by today's loader and hashed by the live hasher; the run's own status names the deliberation it used | today's loader refuses the old file |
| rule texts | the library's rule file as committed then | — |
| `model_id` | the run's own transcript header, else its status | the run dir is gone |
| model (catalog name) | the routine's own `models.main` | the routine ran on the system model, whose history is on record nowhere |
| effort | the routine's own `efforts.main` (or `system_effort`) | a rebuilt run before 0.420.0, when effort lived on the unversioned catalog row — unknown, and before 0.396.0 the subscription transport dropped it anyway |
| recipe | the record's `recipe_commit`, else the recipe version committed then | — |

`quality` comes from the run's `status.json` and transcript where retention kept them (two runs
in three): a key a file lacks, or a count its release did not RECORD yet
(the backfill carried its own floor per count, below which a release could not have recorded it),
stays absent — unknown, never zero. The person's interventions
are counted as a live run counts them: mid-run messages that are not an answer the run asked for,
nothing the engine wrote (it stamps a `source` on every note, assist and warning), no report and
no machine channel.

A rebuilt fingerprint says so (`source: "reconstructed"`) and names what it could not recover in
`unknown`. **An unknown component is a wildcard**: it never makes a change, a change's `what`
names only components known on both sides, and every verdict drawn on a rebuilt run carries
`reconstructed`, which the console marks `≈`. The runs fingerprinted live by 0.398.0 were
corrected in the same pass: their config hashed again under the allowlist, and the `model_id`
0.398.0 did not record read from their own files.

The engine reached a run at the daemon's next RESTART, not at the merge, and nothing records the
restart — so a run started between a merge and the restart is attributed to the newer release:
the one error the reflog cannot remove. A pruned run dir an operator still has in a backup can be
STAGED for the migration under `.control/migrations/run-records-evidence/<slug>/<run_ts>/` (its
`status.json` and transcript) before the boot that runs it; the directory is removed once the
rewrite lands. What it did is recorded in `.control/migrations/run-records.json`.

### In the console: production and development apart

The operator's order (2026-10-08) was to *clearly distinguish production related information from
development related information*, without cluttering a console that is text heavy already. The
rail says it first: **Work** (Conversations, Decisions, Messages) and **Fleet** (Routines, Browser,
Desktops) are PRODUCTION — the routines doing their jobs and what they need from you; **Develop**
(Changes, Stats, Library) is DEVELOPMENT — how the system is changing and whether that helps;
**System** keeps Settings and Help. The Develop group is one quiet band of IRIS (the palette's
structure colour): a tinted block of the wide rail, a tinted run of icons on the narrow one, a
tinted segment of the phone's bottom bar — never a row of its own. The development pages carry
an iris `development` kicker over their title and iris section ticks.

- **Changes** (`#/changes`, `views/changes.js`, `GET /api/changes`) — a **Weeks** strip of small
  multiples (`components/sparkline.js`: runs, failed, lines met, tokens× against each routine's
  own median on a log scale clamped ×0.25–×4 with a dashed ×1.00, interventions and challenges per
  run, recipes judged — the share of the week's settled recipe changes whose both sides reached
  `MIN_RUNS`, `measures/changes/timeline.py`, pending ones apart; no reading is a gap, mostly-rebuilt weeks are shaded, the releases first run that week are
  ticks, each week's column is its own readout); **Releases**, the newest 12 then "show all"
  (version · first seen · routines pooled · the pooled verdict · token ratio · met change in
  percentage points; "+N releases in window" and "N left out" only when non-zero; a `too few
  runs` release recedes); **Model & rule changes**, 10 then "show all" (the verdict pooled where it
  was the only change, "alone in A of R"; "with other changes: <verdict> (R routines)" when it also
  came in a batch; each routine's own chip, more than three `too few runs` folded into one count,
  archived routines named "(archived)" and unlinked); and **Routines** (each routine with a
  measured change · how many · the newest verdict · when). `≈` beside a verdict means it rests on
  rebuilt runs (`components/change-folds.js`, which also keeps a list's folds open across a live
  re-read).
- **One routine** (`#/changes/<slug>`, `views/changes-routine.js`, `GET /api/changes/{slug}`) — its
  own Weeks strip (tokens×, turns×, lines met, interventions); its changes newest first (when ·
  what changed, e.g. `recipe 1a2b3c4→3c4d5e6`, `model Opus high→Sonnet high` · runs before →
  after · the verdict chip · three tiny marks for correctness, completeness and effectiveness · the
  engine releases inside its windows, as a range "0.379–0.391 (4 releases)" past two), each row
  opening onto its signal table and its moment table; a last **failures** column carries the
  moment test (`components/change-moment.js`: `✓N gone` in the ok tone, `+N new` in the failure
  tone, an aim's verdict, ⚠ when the window was confounded); consecutive `too few runs` changes
  the moment test could not judge either fold into one line "N changes came faster than it ran ·
  dates" (one it judged keeps its own row), more than three rule entries read "N rules revised", and the
  list shows 10 then "show N older"; the **Model fit** table, where a rebuilt group shows its
  provider id and "≈ N"; and **Recipe health** (the version table, the regression banner with its
  roll-back, the cautions' tallies).
- **The production routine page** (`#/routine/<slug>`) carries exactly one line about any of it,
  under the routine's name (`components/dev-line.js`, `GET /api/changes/{slug}/summary`):
  `DEVELOPMENT · 3 measured changes · latest ▲ IMPROVED`, a quiet link into the routine's view.
  It wears SUMMONS when the newest change regressed or recipe health flags the newest recipe
  change — there a person should look.

The verdict chips speak the chip state vocabulary (`components/change-marks.js`): improved is ok,
regressed the failure tone, mixed the warning one, `no effect` and `too few runs` quiet, and
`measuring` signal without a pulse. Every mark carries a glyph and its word in a tooltip, so no
state is told by colour alone. The pages re-read on a finished run only (and on a reconnect),
debounced (`components/run-finished.js`) — never on `llm_task`/`llm_process`.

## Per-util execution stats (Stats tab → Global utils)

Every util call is counted by outcome in the engine (`RunContext.util_stats`) and folded
into the run's usage record:

- **ok** — exit 0.
- **error** — the util ran and failed (non-zero exit).
- **usage_error** — exit 2, argparse's bad-arguments convention: the deterministic
  "called with wrong syntax" signal (a util not using argparse may exit 1 for
  everything; then its usage errors count as plain errors). Since D340 this is also the
  one outcome that costs the run NO TURN: the refusal hands back the usage block, so the
  corrected call lands on the same turn index (`engine/observations/outcome.is_usage_refusal`). The
  count is unchanged — the tax it measured is what the credit removes.
- **missing** — called by a name that isn't in the library.
- **denied** — a permission refusal (reserved util switched off, or the util kind
  excluded by the workflow's `tools:`). Denials are rejected inside the schema-retry
  cycle and never reach the executor, so they are counted at the validation seam
  (`engine/actions.util_rejection_outcome`) — the only place they exist.
- **rejected** — a malformed call (schema/field problems).

User slash commands run the same gates and count the same way. The catalog pseudo-utils
(`list`, `show`) are discovery, not execution — never counted. Nor is a call its run's abort
ended (`aborted` on the observation, exit 130): stopping the run says nothing about the util,
so neither the engine nor the transcript backfill counts it. Subrun records carry their
own counts; parents never fold them in (the read-model sums records at every depth).

`rsched/readmodels/stats/util_calls.py` joins three sources into the Stats tab table:

1. **Library git history** (one `git log` walk, memoized on the library repo's reflog, which
   every commit and pull appends to): created = oldest commit touching `utils/<name>/`,
   last revised = newest.
2. **The stream**: per-run outcome breakdowns, first/last execution timestamps.
3. **Transcript backfill** for pre-stream history: runs whose records lack the `utils`
   key are scanned for util observations (every level of the run tree — a child's own
   children nest under its `sub/` — gzip included), memoized per file behind a stat
   fingerprint and pruned to the runs still uncounted. Backfill sees executions only —
   rejected/denied calls never became observations back then, so those counts honestly
   start at the stream's adoption.

The Stats tab computes that table live per request. The PERSISTED copy
(`util_calls.snapshot_path()`, under `XDG_STATE_HOME` so a Landlock-jailed util can read it —
the `util-stats` global util is its only reader) is written by exactly one process: the
daemon's `daemon/watches/util_stats_snapshot.py`, a bus subscriber that recomputes once per burst of
`run_*` events, in a thread, debounced (5 s of quiet, capped at 60 s). Every engine used to
write it at its own run end — all three sources re-read per run, for a file no engine reads —
and a burst of finishes paid for it once each. Consequences worth knowing: a run started
outside the daemon (`rsched run-once`) publishes no bus event and so does not refresh the
snapshot by itself (the next daemon-fired run does), and the file can lag a just-finished run
by the debounce window. Neither touches the Stats tab, which never reads it.

## Output compression (Stats tab → Output compression by routine)

A mechanism that spends run time to save tokens has to be able to show which of the two it is
actually doing, per routine. Compression is engine behaviour rather than a setting, so a routine
with no row is one with no counted run since the tally began, and a row with no applications is
one whose outputs never qualified. Each run tallies its own compression outcomes
(`RunContext.compression_stats`) into its workflow-usage record;
`rsched/readmodels/costs/compression.py` rolls the records up per routine, and `since` names the
oldest counted record so the table never implies a longer history than it has.

The reading is three columns wide: `applied ÷ attempts` is the hit rate, `~tokens saved` is the
recorded estimate (preview characters ÷ 4 — never a billing figure), and `rejected` is the half
with no upside, where the compressor produced a result the engine's own verification refused and
the original was kept. Rejections cost the same wall clock as applications, so a row where they
dominate is a routine paying for the feature and getting nothing back. Mechanism, eligibility and
the verification itself: [docs/output-compression.md](output-compression.md).

## Outcomes: what a routine exists to produce

Every reading above judges the PROCESS: did the run fail, did it meet its Done-when lines, did it
cost more than its usual. A routine can pass all of them and produce nothing — freelance-radar
did for four months (89 applications, zero interviews), grants-radar for 14 runs (no new
programme), and every judge on the instance, self-audit's included, read the routine's own
account and called it healthy.

So a routine declares its OUTCOME contract in routine.yaml (`outcome:`, `config/outcome.py`):
its `principal` and up to six `measures`, each `{id, label, kind, better}` — a `count` is a
running total (applications sent, euros won), a `level` a current reading (a weight, the
programmes on the list). Its own `scripts/outcome.py` reads its state and prints one JSON
object `{<id>: <number>}`; the engine runs it in the run's jail after the last turn of every
depth-0 run (`engine/finish/outcome.py`) and records what it printed — checked for shape only — as
`outcome_measures` in status.json and in the usage row, `{"values": …}` or `{"error": …}`. A
failed or malformed reading is an error, never a zero.

`readmodels/outcome_series.review` reads that back over a window of weeks (default 4) — for each
measure the readings, a count's change or a level's first → last, and `per_unit`, the window's
volume per unit of progress (null when it made none); beside it the window's runs, volume and
notional dollars. `GET /api/changes/{slug}/outcome?weeks=N` serves it and the Outcome panel
LEADS the routine's development view (`components/outcome-panel.js`). It reads nothing the
routine says about itself. routine-improver's outcome review reads the same series first, for
every target, before any health claim (its recipe), and the setup surface's outcome row makes
the contract mandatory (docs/rules-permissions.md, "The outcome row").

A NEW routine is born with it. `create_routine` refuses to create or queue anything without
`produces` — `principal: <who>` and one `<id> · count|level · higher|lower — <what it counts>`
line per measure, in the person's words (`authoring/outcome_contract.py`) — because "what is this for,
counted how" is the question freelance-radar was never asked. Scaffold writes it into
routine.yaml as declared (the person's confirmation of the draft is the accept), the recipe
generator must give `## Done when` a line naming the measures, and scaffold also writes a
`scripts/outcome.py` STUB derived from those same lines (D283/D286,
`rsched/authoring/outcome_stub.py`), so the FIRST run records a reading rather than an error: a
routine whose contract was demanded and whose script was never written reported
`{"error": "the routine declares an outcome but has no scripts/outcome.py"}` at every run and
its own settings page called it `unmeasured` on the day it was created. The stub counts every
measure out of `state/outcome.json` and carries a TODO per measure; a later run replaces that
placeholder with real counting from the records its stages keep. Once it counts for real, a
measure the records cannot support is left out — and the engine records `{"error": …}` for the
whole reading, never a zero.

## Process overhead: does a run go to its task?

An outcome says what a routine PRODUCED; it cannot say what its runs spent their turns ON. On
2026-11-06 a hand classification of ~10,500 turns found 12 of 24 routines spending most of their
runs on bookkeeping — reading their own recipe stage by stage, keeping LEDGER.md, phase files,
notes and state ledgers, re-filing records, and turns the harness took back — and nothing on the
instance had said so. The operator's standard is that this is a critical failure that must never
again go unnoticed, so it is measured on every run and held as a fleet invariant.

**Per run** (`engine/overhead.py`): every landed action is TASK, PROCESS or FRICTION, decided
deterministically from the action and the observation the transcript records for it — memory,
rules, goals, jobs and the finish are process; a file action is process when every target is a
process artefact (the recipe at any depth, `.memory/`, `inbox/`, `runs/`, the engine's own
`state/` files, anything whose name carries ledger/backlog/journal/worklog/changelog/tracker/log
as a whole WORD — `mail-log.jsonl` is a record, a publisher called "journalhub" is not); a call is
process only when everything it names is (or its program is a ledger tool), and a `shell` over
nothing but the routine's own `state/` is the run hand-keeping its records. The CURRENT run's
children's work — `runs/<its ts>/sub/…` and a hand-back in `artifacts/from-sub-…` — is the
task's delegated product, whatever it is named; a held action, a
deferred finish, an engine refusal, a failed util/script, a schema-rejected reply and every
NOT EXECUTED chain element are friction. Product data written to `state/` stays the task's, and
so do `report` and `ask_user`, which ARE the product for some routines.

An action the run took **BY RULE** is its own bucket (`by_rule`, D331): the finish the engine
requires of every run, the outcome script, and a read of the run's own `main.md` or
`stages/<name>.md` — the recipe ORDERING that read. It is COUNTED, so it stays in the share's
denominator and the measure still reads the run's whole length, and it is NOT in the numerator,
because the numerator is what a recipe revision could remove. Without that split the share had a
floor that ROSE as a routine got shorter (library-sync, median 10.5 turns, flagged at 30% where
the outcome script and the finish alone are a fifth of the run before any work happens), and the
event's own remediation sentence asked short, correct runs to stop keeping records their
instruction requires. A `cd <dir> &&` preamble is read as the BASE for the relative paths after
it rather than as an operand of the work, so the identical one-liner no longer scores
differently with and without the prefix.

The run records `{task, process, friction, by_rule, process_share}` —
`process_share` = (process + friction) / all four — as
`overhead` in its status.json and `quality.overhead` in its usage row, at its end
(`engine/loop/runend.py`), over the whole run's transcript, so a resumed run's newest leg carries
the run.

**The REVIEW LEG is not the task, and is measured apart** (`engine/finish/reviewleg.py`). A run whose own
record gave it a reason looks back once at its end, on the same cached prefix, and keeps what a
later run needs in `.memory/` — the learning that used to be a task turn. Its span (its opening
note to the run's finish event) is left out of `overhead` and `frictions` alike
(`frictions.in_task`), and what it did is recorded as `quality.review` —
`{reasons, turns, wrote, deleted, stopped?}`. Its tokens are the run's: they are in the row's
usage like every other call the run made. Which notes a routine's runs actually READ is counted
per note in `.memory/.reads.json` (`engine/memory/notereads.py`), and a note no run has read in 20 runs
is named to the review leg, which may fold it into the note that covers it.

**Is a POINTER worth its prompt bytes? Measured 2026-12-06 across the fleet: 85 pointers issued,
12 followed — a ratio of 0.14.** `recall.at_memory` points a run at one of its own notes above
the archive layer's floor, and the same store counts `pointed` against `pointed_read` per note,
which is what makes the question answerable rather than arguable. The spread is wide (self-audit
41 pointed / 2 followed; `library-sync` 1/1) and an unfollowed pointer is not by itself a bad
pointer — the run may already carry what the note says — but 0.14 is the answer D260 asked for
before WIDENING that layer, and it is a no: a second pointer per run would cost every run bytes
on the evidence that six in seven go unread. What the same design chose instead is the
`pre-finish` assist on `notes-outgrew-memory` (docs/rule-assists.md), which costs a turn only
when a routine's notes have actually outgrown its notebook.

**Per routine** (`measures/overhead_reading.py`): the MEDIAN `process_share` of the newest
`overhead.WINDOW` (5) measured depth-0 runs UNDER THE ROUTINE'S CURRENT RECIPE, judged once there
are `MIN_RUNS` (3), against `overhead.THRESHOLD` (0.27). A run counts only when its row's
`recipe_commit` is the routine's current recipe version (the newest commit touching main.md,
stages/ or tuning.yaml), so a recipe revision RESETS the window: on 2026-11-06 every recipe was
cut of its bookkeeping in one sweep, and a window still reading the old recipe's runs would have
told each repaired routine to propose revisions for bookkeeping already gone — new bookkeeping. The bar is CALIBRATED, not chosen: run over the hand-classified runs
themselves, the classifier's medians put 11 of the 12 bookkeeping-dominated routines at 0.277 or
above and all 8 healthy ones at 0.263 or below, and 0.27 is the middle of that gap (the table
below, with the one miss — self-audit, whose item ledger is named as nothing —
and four rules measured and rejected; re-measured 2026-11-19 over the same runs after the
whole-word and child-work rules, two figures moving by ≤0.003). A fifth rule is held back: reading
the run's own spilled `.util_outputs/` as the purpose of the call that produced it drops two
flagged routines to the highest healthy median, so it waits for a fresh hand calibration. That miss is a limit of the method: bookkeeping kept on a
DOMAIN ledger — named for what it tracks, worked through the routine's own scripts, or filed as
reports — is invisible to a conservative classifier, and routine-improver's outcome review (a
routine whose outcome series stays flat while its runs finish `ok`) is the complementary net. The usage stream is the ONE source: a run whose row
carries no `overhead` is unmeasured and left out, never recomputed from a transcript and never a
zero. The kept runs before this release were measured once, at boot, from their transcripts.

The calibration itself — the median of per-run shares, as the invariant reads it, against a hand
classification of the same runs:

```
    judged bookkeeping-dominated (hand task %)   median   |  judged healthy (hand task %)  median
    library-sync (25)                             0.583   |  voice-model-trainer (66)       0.263
    token-lab (49)                                0.467   |  funscript-trainer (65)         0.255
    rules-review (43)                             0.411   |  global-utils-review (65)       0.232
    moltbook-heartbeat (48)                       0.409   |  deficit-coach (77)             0.216
    vodafone-outage-claims (43)                   0.396   |  scheduler-improvement-res (61) 0.204
    predatory-publisher-tarpit (38)               0.380   |  scheduler-builder (68)         0.160
    llmsectest-weekday (42)                       0.350   |  folder-reorg (80)              0.155
    config-optimizer (48)                         0.344   |  routine-improver (71)          0.136
    uncensored-model-radar (43)                   0.335   |
    fau (42)                                      0.308   |  borderline (not scored):
    tv-show-tracker-seedbox-manager (39)          0.277   |  doppelcheck 0.267, freelance 0.263,
    self-audit (45)                               0.206   |  grant-hunter 0.244, website 0.223
```

library-sync's row predates a fix; its runs now land four actions (`MIN_ACTIONS`). Re-run after
the classifier learned to resolve the own dir NAMED (`cd <dir> &&`): eight medians rose, none
crossed the bar either way, so the midpoint stands — but a share recorded by the earlier
classifier for a routine whose shells carried that prefix is not comparable with one taken since.
Measured and rejected, each because it put a healthy routine over the bar: counting
`report`/`ask_user` as process, counting every `state/` read, not counting the finish, and
`changelog` outside the own dir.

Where the reading goes, over the bar:

- **the blocked-work surface** — `process_overhead_high` (routine, `median`, `threshold`, the
  `runs`), filed at a run's end by `measures/overhead_alarm.py`, at most once a day per routine.
  The latch is the health stream itself, so a restart cannot re-file it, and it is not a
  `REPEAT_COOLDOWN_HOURS` row because nothing the blocked fold counts may be;
- **the setup surface** — the `recipe:overhead` NOTE with its `revise_recipe` remedy
  (docs/rules-permissions.md), which is also the `NOTE` line `rsched validate` prints;
- **the run itself** — one `PROCESS OVERHEAD:` line in the boot digest's FINISH block, right
  after the D200 recipe-revision ask, asking that the revisions remove the bookkeeping
  (docs/prompt-anatomy.md). Never the harness contract: it is budget-capped and every routine's.

And one surface reads the measure WHATEVER it says, because its question is a trend rather than a
verdict: the health view's per-recipe-version table carries the median as its own column beside
median turns and volume, with the bar as the reference and a version at or over it marked. Three
of the readers above are read by a model, and the fourth is a verdict row — none of them answers
"is this routine drifting toward the bar?" or "did my recipe revision buy its improvement?",
which is a column's job (R4095; the rule that development information belongs on the routine's
development view, operator, quoted at `static/views/routine-health.js`).

## What a run costs (`volume` and `notional_cost`)

`tokens` — fresh input + output — is what a token BUDGET meters and nothing more: adapters keep
prompt-cache traffic out of it so a budget keeps its meaning. It is not a cost. freelance-radar's
last run read `tokens: 650,520, cost: 0.0` while it pushed 33 million cached tokens through the
model, and every ranking that read `tokens` (routine-improver's orient, the trend alarm, the Stats
tab, self-audit's cost alarm, which F545 then called "real but benign") put it among the cheap
routines. On a subscription transport `cost` is 0.0 on every call, so it ranks nothing either.

Every usage row therefore carries the spend in full (`usage_stream.spend`, one place):
`tokens`, `cached_in`, `cache_write`, `volume` (all four token classes together — the whole
context the model processed) and `notional_cost` (the leg at list price). **Every cost ranking
reads `volume`**: the trend alarm and the version buckets (`volume_median`), the change signal
(`volume / run`, floor 2M), model fit, the Stats slices and the monthly spend series (which also
shows `notional`), the dashboard's spend line and heartbeat.

`notional_cost` comes from `endpoints/catalog/prices.py`, priced at the instrumentation seam the moment a
completion finishes — so a recorded figure is what those tokens cost THEN. One source per model,
decided by its ROUTE, never a chain of guesses: a metered route is priced by its provider (the
bill it REPORTED on the call — OpenRouter's `cost`, an Otari gateway's `cost_usd`, read into
usage `cost` by `endpoints/usage.reported_cost` on both wires — else the prices it publishes for
that exact id — OpenRouter's `/models`, Nano-GPT's `/api/models`); a subscription route at the
model's LIST price from the public reference catalog under the name vendors share (a proxy's
`claude-haiku-4-5-20251001` is OpenRouter's `anthropic/claude-haiku-4.5`, and a gateway's
`claude-opus-5-metered` — the paid route of the same model — is `anthropic/claude-opus-5`). The
gateway reports a subscription call's bill as zero: true, kept as its `cost`, and no price, so
its notional is still the list price. The rates are re-read daily with the model limits into
`.control/model-prices.json`. What no source publishes is UNPRICED — a model without a price, or
a call that used a token class whose rate its source does not publish, gets no figure at all, and
the cache's `unpriced` list names every such configured model; nothing is estimated, defaulted or
borrowed. Rows from before 2026-10-17 carry `notional_cost: null` (what those tokens cost at the
prices of the day was never recorded), and their `volume` was backfilled from what each run
itself recorded, `null` where nothing did.

### …and what a cost BUDGET meters (`budgets.max_cost`)

The same figure, live: `max_cost` is checked against `endpoints/usage.dollars_spent(ctx.usage)` —
`notional` first, a reported `cost` only as the fallback for a reading that never passed the
pricing seam (F758). It read `usage["cost"]` alone until then, and that key was written by exactly
ONE adapter (`endpoints/wire/openai_compat.py`, OpenRouter's credit accounting): no `anthropic`
endpoint reported a cost (the adapter has read an Otari gateway's `cost_usd` since 0.484.0), so
a ceiling set on a routine whose model resolved there bounded nothing at all — documented as "a whole-dollar ceiling on real provider spend" while 17 of 30 enabled
routines inherited such an endpoint through `system_model`. Three consequences worth stating
plainly:

- On a **metered** route the cap is real spend: `prices.price_usage` takes the provider's own
  reported figure as the notional one, so the two numbers are the same number.
- On a **subscription** route it is LIST-PRICE dollars — what those tokens would have cost bought.
  That is not an invoice, and a run can trip a dollar ceiling having been billed nothing. It is
  the only dollar figure that exists on such a route, and the alternative was a ceiling that
  bounded nothing.
- An **unpriced** model (nothing published for it, or a token class whose rate is not published)
  still gets no figure, so a cap on it meters 0.0 and never trips. The cache's `unpriced` list is
  where that shows; a ceiling cannot be enforced against a price nobody publishes.

A child's slice of a cost budget is derived from the parent's remainder, so that allocation was
wrong in the same way and is fixed by the same change.

## Prompt-cache health (Stats tab → the `prompt cache` card and the `cache` column)

Every slice carries BOTH halves of the cache traffic — reads (`tokens_cached`, ~0.1x
price) and writes (`tokens_cache_write`, ~1.25x) — because the ratio between them is the
only reading that tells a healthy run from a broken one, and the reads alone actively
mislead.

The failure it exists for: when a transport stops resuming its session, the static
system+tools prefix keeps hitting, so `cached_in` stays large and the volume columns look
normal — while the whole conversation is re-WRITTEN every turn instead of re-read. That is
a 12.5x multiplier on identical work, and in September 2026 it ran for four days
(read share 95% → ~49%) and exhausted a weekly subscription limit before anyone saw it;
the run's prompt tokens actually FELL 4x over the window.

- `endpoints.usage.cache_read_share(usage)` computes reads ÷ (reads + writes) for one usage
  record, and returns `None` when the transport reports no cache traffic at all — an
  endpoint that does not cache is absent from this reading, never degraded by it.
- The Stats tab shows the instance-wide share as a headline card and per-row shares in
  every slice table, marked red under 50%. The SLICE is the point: the September regression
  was one endpoint going bad next to healthy ones, which a total hides and a per-endpoint
  row makes obvious.
- At run finish the engine emits a `cache_read_degraded` health event when a run's share
  falls under `CACHE_SHARE_FLOOR` (0.5) with at least `CACHE_SHARE_MIN_TOKENS` (200k) of
  cache traffic behind it (`engine/loop/runend.py`). The event carries `cache_read_share`,
  `cache_read_tokens` and `cache_write_tokens` as structured fields so a health sweep can
  filter on them, and self-audit reads the same log. Like the cost-trend flag it is a STANDING
  CONDITION, so it is filed at most once per routine per 12 hours
  (`health.vocab.REPEAT_COOLDOWN_HOURS`): a resumed run reaches run end once per resume, and a
  degraded prefix is one fact however many times the run finishes.

Per-turn detail lives in each run's `llm-tasks.jsonl` sidecar: a healthy run's `cached_in`
GROWS turn over turn; a broken one has it PINNED at the static prefix while `cache_write`
tracks the conversation.

The sidecar's phases are `started`, `attempt`, `finished` and `failed`, all on one call id.
An **`attempt`** row (F655) means the call is being RETRIED: `attempt` is the try now starting,
`tries` the total allowed, `after` what ended the previous one (a 600 s read timeout, a 429, a
5xx) and `retry_in` the wait before it. A run that looks frozen is read here: three attempts of
600 s used to hide behind one `started` row, so a retrying call and a thinking one were
indistinguishable. In the LLM activity dock the same record shows as the status `retrying` —
warn ink, the row saying `attempt 2 of 3 — after …` — and it still counts as in flight.

## The BETWEEN-runs prompt-cache gap (Stats tab → Between-runs prompt-cache gap)

Everything above reads cache traffic WITHIN a run. Nothing read the interval BETWEEN two fires
of the same routine, which is where the provider's cache expires: turn 1 of the next fire
re-writes the whole system+recipe+digest prefix at the cache-WRITE rate (1.25x input) instead of
reading it back at the cache-READ rate (0.1x). That difference is billed on every scheduled
fire. `readmodels/costs/cache_gap.py` measures it per routine and `/api/stats` carries it as
`cache_gap` (F507/D163).

The source is each retained run's TRANSCRIPT, not the usage stream: `.control/workflow-usage.jsonl`
carries a leg's SUMMED cache traffic, in which a run's cold first write cannot be separated from
its own later re-reads. The first metered `assistant_action` row is turn 1 — verified over this
instance's 676 retained metered runs on 2026-10-26: every one of them is `turn: 1`.

Four states per fire, and the fourth is the one that keeps the number honest:

| turn-1 usage | state | priced |
|---|---|---|
| `cached_in` present | WARM — the prefix survived the interval | no premium |
| `cache_write`, no `cached_in` | COLD — the cache had expired | `cache_write x (write_rate - read_rate)` |
| neither | the endpoint reports no cache traffic at all (absence is not a hit) | never |
| turn 1 unreadable | **UNDETERMINED** | never, and never zero |

Three measured constraints the module is built around, all from 2026-10-26 over the live
instance (`scheduler-builder/scripts/cachegap_probe.py` re-measures any time):

- **The head window has to be generous.** Turn 1's row sits on transcript line 2 in 259 of 676
  runs, but BEYOND LINE 8 in 77 of them (11.4%), as far as line 34 — pre-turn-1
  `user_injection` (1479 across 675 runs), `error` and `answer` records push it down. An
  eight-line window dropped all 77, biased toward the routines with the most inbox traffic,
  understating the instance premium by 22% ($102.15 against $124.58). `HEAD_LINES` is 200.
- **A metered row need not name its model.** Six runs (newsletter-digest/20260717-040002 and
  five token-lab runs) carry a turn-1 row with `cache_write` and no `model`. Their cache state
  is readable, their price is not: classified, counted as `unpriced`.
- **A fire that cannot be read stays in the denominator** as `undetermined` (4 of 686 run dirs).

`premium_usd` is an UPPER BOUND, for a measured reason: a warm first turn still writes most of
its prefix anyway — `warm_read_share` is 0.3216 across all 211 warm fires — so the warm
counterfactual is cheaper than a cold start, not free. And the 8.05M tokens warm fires re-wrote
on their own first turns are deliberately NOT priced: part is prefix the cache lost, part is
genuinely new content, and a usage row cannot tell them apart. `warm_write_tokens` carries the
quantity so the unpriced remainder is visible on the page rather than implied away.

Subruns are excluded (a child's turn 1 inherits its parent's live session, so its first write is
not a between-FIRES gap); conversations are rows of their own, as the rest of the tab counts
them.

## A cooling primary model (`model_failover`, `model_chain_exhausted`)

The same shape of invisible cost, in the model layer. A catalog model's `fallbacks:` chain
makes a cooling primary SURVIVABLE per run — the turn fails over, the run finishes `ok`, and
the extra wall-clock and tokens are charged to nobody's report. So the fleet can spend its
busiest hours on its second-choice model and every health signal reads clean.

Measured on 2026-09-16: 11 of 13 fleet runs opened with `All credentials for model
gpt-6-astra are cooling down` (81 errors across the fleet); all 13 finished `ok`, and the
health stream for that window held exactly one event, about an unrelated oversize file.

- `engine/models/fallback.py` emits `model_failover` on EVERY switch — the event that answers "what
  is the fleet actually running on today". It carries `model` (the chain HEAD, the key to
  group by), `from_model`, `to_model` and a `reason` (`rate_limit` · `auth` · `server` ·
  `refusal` · `empty` · `other`) as structured fields. Over ten days in September 2026 there
  were 123 switches and one `model_chain_exhausted`, so a stream carrying only the latter
  reported ~1% of the movement: a dead proxy refresh token and a weekly quota pushed 28 runs
  onto metered models at `effort: max` and the operator found it days later, by reading
  transcripts.
- `model_chain_exhausted` is the same seam's harder failure: a role's WHOLE chain unusable
  mid-turn — every member failed hard, is cooling, or is out of allowance. It carries `model`,
  `last_model` and `cooldown_s`, plus `chain_members` (per member: cooling, seconds left, and
  whether its failure outlasts a cooldown) and `not_cooling`. A `model_failover` costs money; a
  `model_chain_exhausted` costs the run. Since the last-resort reach-back, the chain also has to
  have nothing REACHABLE behind the failure, so a non-zero `not_cooling` with no `durable`
  member beside it is a defect to report rather than the known gap it once was.
- Read both by the HEAD, not by the count: one event is a provider hiccup, while a run of
  them sharing one `model` is a primary that is not serving the fleet. The per-run transcript
  `error` event with its `failover` payload stays the record of which model served a given
  turn; these are the fleet-level aggregate that no per-run artifact can give you.
- A switch is FORWARD-ONLY inside a run (`endpoints/failover.py`), so repeated
  `model_failover` events for one run_id mean successive members failing, never the same
  primary flapping back in every five minutes. The ONE exception is the last-resort
  reach-back: when the chain has nothing left ahead of it, a member whose cooldown has lapsed
  and whose failure was not a spent allowance is taken instead of killing the run, and that
  switch carries `last_resort: true` in its transcript `failover` payload. So a run_id with
  two `model_failover` events and no `model_chain_exhausted` may be a chain that went down and
  came back, which is the intended outcome, not a flap.

## Token pace — anticipating the budget, not reporting the bill

The monthly spend reading above says what a routine HAS spent. That never answers *when do we run
out*, which is what the operator asked the Routines page for, so `readmodels/stats/token_pace.py` adds
two readings over the same series (one parse, already made for the spend line):

* **per routine**, on its card beside the spend line — tokens this month, and this month's rate
  carried to month end (`token_pace` in the card payload);
* **for the whole instance**, as a chip at the head of Stats — `GET /api/routines-token-pace`,
  because a subscription's window is spent by every routine at once and no single card can show
  that.

**No ceiling is claimed, and that is deliberate.** Per-routine `max_total_tokens` defaults to
-1 (unlimited) and nothing sets it, so a "% of budget" figure would divide by a number that does
not exist; the ceiling that really binds is a subscription's rolling window, which belongs to the
model gateway that owns the logins. A rate and a destination let the reader compare against
whatever ceiling they actually hold.

A projection is honest only while it is labelled one: none is offered before the month is
`MIN_ELAPSED_FRAC` (15%) gone — one heavy run on the 1st would otherwise "project" thirty times
itself — and `elapsed_frac` always rides beside the figure, so the share of the month it is
extrapolated from is visible. A month already over projects to its own total, because it is a
fact rather than a forecast. `tokens` leaves the prompt cache out while `volume` is the whole
context the model processed; both are carried, since which one runs a budget down depends on the
route.

## Blocked work (`/api/health/blocked`)

Everything above measures runs that HAPPENED. 21 health events record the opposite —
`postdeploy_failed` (the daemon's own post-boot checklist found that what it serves, or what it
can write or back up, is not what the deploy intended — most sharply a build that did not
relaunch, which is a deploy that was due and did not land; `daemon/watches/boot_checklist.py`),
`fire_refused`, `lane_fire_refused`, `fire_paused`, `lane_fire_paused`, `fire_missed`,
`lane_fire_missed` (a fire due while the daemon was down, `daemon/missed_fires.py`), `oneshot_skipped`,
`lane_chain_stopped`,
`lane_chain_member_skipped`, `scheduler_tick_error`, `commit_failed`,
`backup_stale`, `migration_expired`, `migration_due_soon`, `obligation_overdue`,
`finish_gate_failed`, `item_dropped_live`, `model_chain_exhausted` and
`process_overhead_high` (a routine's run time going to its own process rather than its task —
"Process overhead" above) and `answer_undelivered` (an answer of yours that no run will
ever read — `scheduling/answer_pickup.py`) — and no run page, Items row or Stats slice can carry any of them: the first six produce
no run at all; a commit that did not land happens after a run's finish is written, or
outside any run (a web edit, a boot seed sync, a migration); a finish gate that RAISED
(F678) leaves a run that reads as finished on every surface, because it did finish — on its own
authored status and summary, with the checks that should have judged that ending never run; and
an EXHAUSTED CHAIN (F716) is a turn that
could not be taken at all — every model in the role's chain failed hard or was cooling. That last
one does leave a failed run page, which is why it was left off this fold for so long, but when
the cause is the host's shared proxy the failure is never one routine's: on 2026-10-19 eight such
events, every one a claude-proxy 503 `auth_unavailable`, killed legs of three routines and a
per-routine run page is precisely the surface that cannot say "the fleet has no model". They had fourteen writers and
no reader inside the product: the nightly audit opened `.control/health-events.jsonl` over
ssh and the console showed none of it, which is how F316's week of missed lane fires
passed with zero signal.

`health/stream.py` is the ONE parser of that file and `health/reads.py` the fold behind
`GET /api/health/blocked?days=<1..90>`: one row per (event, subject) with `count`,
`first_ts`, `last_ts` and the NEWEST `detail`, newest first, plus `vocabulary` — what each
event name means — so a console renders a label it was not compiled with. `subject` is the
event's own `routine` field: a routine slug for a refused fire or a capped trigger, an
opaque LANE ID for a lane's refused, paused or stopped fire (resolve it against the lane
store, never by reading a prefix), the repo's directory name for a commit that did not land
(a routine's slug, or the library's own directory), empty for a scheduler tick. `total: 0`
is the healthy reading.

**WHO CAN CLEAR IT is the second question, and the one a badge can carry** (F796,
`readmodels/health/operator_blocks.py`). Every row of this fold also says whether it is a block
NOTHING INSIDE THE SYSTEM WILL CLEAR: `operator: true` plus `waiting_on_you`, the sentence
naming what only the operator can do, for `backup_stale` (a host unit did not complete),
`fire_paused` / `lane_fire_paused` (scheduling is paused and due fires are being dropped, never
made up — D237), `oneshot_skipped` (consumed unfired), `lane_chain_member_skipped` (a lane
names a member that is not a routine in any home) and `answer_undelivered` (an answer of his no
run will read). A row counts only WHILE ITS CONDITION STILL HOLDS (2026-11-09,
`readmodels/health/conditions.py`): the pause is still on, the backup watch still reads it stale (its
KEPT verdict, `BackupWatch.current` — the request never reads the backup share itself), the
answer still has no reader, the lane still names the missing slug. One known to be over is
`resolved` — kept on the panel with a line saying what is true now, off the badge — because on
2026-11-09 the badge read 10 for a pause lifted five days earlier and a backup that had come
back; a condition that cannot be told (an `unknown` backup verdict, no current one — never
checked, the check raised, or older than `VERDICT_MAX_AGE_S` — or `oneshot_skipped`) keeps
counting. `operator_total` counts those as DISTINCT
ROWS — one per thing to go and fix, so a pause that ate eight of one routine's fires is one —
and that count is the rail's blocked badge beside Stats, on every page. Everything else clears
itself and is deliberately left off: the next fire, the next tick, a
cooldown lapsing, a later commit, a routine's own next run — and `process_overhead_high` and
`finish_gate_failed` are measurements of runs that DID happen, so a badge counting them would
never be dark, which is the same as not having one.

**Every STANDING row is asked whether it still holds, not only the operator's** (2026-11-19).
A standing condition's watcher files one row a day while it holds, and the fold windows a week,
so a condition that ENDED stood on the panel for the rest of its week: an overhead alarm on a
recipe already revised, a due-soon marker already deleted, an obligation already met. The same
checker now asks each of them of the reader that decides it — `owed_work.overdue` for
`obligation_overdue`, the overhead reading under the CURRENT recipe for `process_overhead_high`
(a revised recipe with no measured run has no reading — the alarm would not file, so the row is over) and `migration_markers` for
the two marker events — and a row known to be over is `resolved`: it leaves `standing_rows`
and the panel's table, and the panel names it in one `N resolved since — …` line instead. The judgement is SERVED, exactly like `vocabulary`:
one module decides it and the console renders what it was not compiled with, so adding an event
to the set lights the badge with no console change.

**A corrected run leaves this fold** (F637/F703). A run that ended not-ok, was resumed and
finished `ok` files `run_corrected` (`rsched/health/correction.py`), and the fold resolves it: the
superseded row — the `attempts_exhausted` turn that ended the run, say — stops being counted,
because the work it owed was done after all. Two rows deliberately do NOT disappear. A
`lane_chain_stopped` whose `stopped_by` member run was corrected KEEPS its row with
`corrected: true` and a detail saying the not-ok verdict is superseded: the chain's remaining
members still never ran, which is the whole claim of that event, and reopening a closed chain
is a bigger change than correcting a record. (The same resolution applies on the wrong-turns
fold below: an `attempts_exhausted` turn of a run later corrected stops counting, while a
`schema_rejected`, `repeat_invalid` or `action_repeat` turn stays — it was paid for at full
prompt price and a later resume does not give the spend back.)

**And the console reads it** (R2653, 0.433.0): the Stats page's **Blocked work** section
(`static/views/stats-blocked.js`) fetches that endpoint on its own window and renders one row per
folded event — the server's `means` as each row's label, so the panel carries no vocabulary of
its own. For three years the endpoint had no console consumer at all, while its handler docstring
explained that it ships `vocabulary` "so the console renders a label it was not compiled with".
The panel renders **when there is nothing too** — an absent section and a healthy one are
indistinguishable, and only one of them reassures, which is also why `backup_stale` was added to
the vocabulary after nineteen unnoticed nights. A lane subject links to the Routines page and
never to a route built from the opaque id; an empty subject reads as "the instance".

Owed WORK lands here too (`daemon/watches/owed.py`, daily): `obligation_overdue` names a routine
whose `state/obligations.json` — what a person asked of it or approved, carried from run to run
until one meets it (engine/goals/obligations.py) — has held an item open longer than a week, with the
item and what the last run left unmet. Since 2026-11-19 only an item whose next move is the
ROUTINE'S OWN counts: a run that leaves a goal unmet may say who it waits on
(`b<n> waits on operator|external|<routine>: <the act>`, engine/finish/accounting.py; one waiting on
the operator is written `do: <his act>; why: <context>`). One waiting on
the OPERATOR becomes his `owed-obligation` card on the Decisions page the next morning — it is
done, drop it, or still wanted (`web/pending/api_owed_obligation.py`; the first two settle it on his
word, recorded under `settled` in the file so a run already carrying it cannot write it back,
and the routine is told in its inbox) — one waiting on another routine that RUNS is that
routine's move, and one waiting on the world is parked for `EXTERNAL_DAYS` (30). Before this,
seven routines' rows on this fold were mostly items no run of theirs could ever clear: a video
only the operator could approve, a payment only he could make, a film not yet released. Its
sibling never reaches this stream: a REPORT nobody
owns for a week (addressed to nobody, or to a routine that starts no run) becomes an
`unowned-report` decision on the Decisions page instead — route it to a routine or close it —
because a homeless report needs an owner chosen, not a count raised.

A WRONG TURN does NOT land here (2026-11-19). `wrong_turn_detected` used to be folded on this
surface, ~230 incidents a week against a handful of real blocks — a stale backup, the one row only
the operator could clear, sat under them. A rejected turn is re-driven and its run goes on, so
nothing DUE failed to happen, which is the one thing this fold says. Its reader is
`readmodels/health/wrong_turns.py` behind `GET /api/health/wrong-turns?days=<n>` and the **Wrong turns**
panel on Stats (`static/views/stats-wrongturns.js`): the same events folded by CAUSE — the detail
with its turn number, numbers and quoted values masked — so `start_line: -40 is less than the
minimum of 1` from one routine and `start_line: -5 …` from another are one row, one fix, with the
routines and models beside it.

The event itself (`engine/loop/wrongturn.py`, R2652): `wrong_turn_detected` is a turn that
came back WELL-FORMED AND WRONG, filed with `reason`, `turn`, `model` and `effort` as structured
fields, plus `action_line` — the rejected action's own canonical one-line rendering
(`engine/actionschema.canon`, screened for stored credentials and capped at 200 characters by
`commandscreen.screened_capped`; absent, never null, when the reply parsed to no action
object at all). The ROW is durable and the specimen it describes is not: the rejected action
itself lives only on the run's transcript, which retention removes with the run directory past
`keep_runs`, so a study of this corpus could recover the action for a fifth of the rows it
counted and designed its fix from that fraction. The field is what a later study reads instead
of the run directory. The seam it closes is a documented one — `engine/models/degrade.py` recovers a
turn that did not come back as an action and carries four ordered nets (two window shrinks, a media fallback, a chain advance),
and **all four fire on a turn that failed to ARRIVE**. A reply that arrives whole and is wrong is,
to that ladder, a success: the engine rejects it, corrects the model, re-drives the same turn, and
the run finishes `ok`. The only trace was a transcript `error` event plus two per-run counters
(`schema_retries`, `schema_forcefails`) that reach status.json and the usage record — so the
FLEET rate, and what turn of a run it happens at, were readable nowhere.

Four reasons, each a failure the engine already detects, none of them a new judgement about a
turn: `schema_rejected` (an invalid action — unparseable, schema-invalid, or refused by a
per-kind/capability/grant check), `repeat_invalid` (a correction that taught nothing — the
IDENTICAL invalid reply again inside one turn, or a rejection **this run already earned at an
earlier turn**, which F736 added: `completion.next_action`'s own repeat flag compares the raw
reply against a per-turn local, so a rejection re-earned 50 turns later was invisible to it, and
in 76 rows it had fired zero times while ten runs repeated one verbatim rejection across turns —
`llmsectest-weekday:20261023-040002` was told `(root): 'say' is a required property` at turns 236,
287, 315, 331, 349, 483, 592, 613, 647, 662 and 683), `attempts_exhausted` (every schema attempt spent,
no action accepted, the run ends), and `action_repeat` (a schema-VALID action landing for the
third time in a row — `repetition.REPEAT_WARN`, where each action is individually well-formed and the
run has stopped moving), and the two shapes that streak cannot see (`engine/loop/repetition.py`, each
filed once per onset beside the warning the run is given): `action_cycle` (two to four actions
taking turns with UNCHANGED results — a waiting kind never forms one) and `varied_failures`
(three DIFFERENT calls of one kind failing in a row, `shell` exempt). ONE row per (reason, turn): a turn rejected three times is one wrong
turn, and the per-attempt record is already in that run's transcript.

The EVENT is a **MEASUREMENT** — no effort is changed, no model is swapped, no attempt is added
by filing it. (What F736 did add, beside it and not in it: a rejection the run has already
earned gets a correction that names the FIELD in the contract's own words and says which turn
first earned it, and that one retry sheds the provider grammar — a lever the retry cycle already
spends on its last attempt. Same model, same effort, same three attempts, and deliberately NOT a
rule that ends the run: those eleven llmsectest turns each recovered, so ending at the second
identical rejection would have discarded 396 turns of finished work.) The measurement line is
deliberate and is the first increment of R2652: the rate it accumulates, read off
this fold, is what a later effort ladder would have to be justified by, and the rows double as
the `(turn, effort-that-sufficed)` corpus the token-lab experiments say this instance lacks. Read
it by `reason` and by `turn`, never as a bare count: a single `schema_rejected` that recovered on
the next attempt costs one extra attempt, while a run of `attempts_exhausted` or `action_repeat`
on one routine is a model that cannot hold the schema for the work that routine does.

What both folds read — the parsed stream, each event's stamp already read as an instant — is
memoized on the stream's stat fingerprint with single-flight misses: this rides a bus-event
refresh path, and an un-memoized parse per request is what starved the daemon behind
`/api/items` and `/api/questions`. The WINDOW is cut at every request over that shared list,
because it moves with the clock while the file stands still: a fold memoized on the file alone
answered for the moment it was first computed until the next append. Stamps are compared as
instants, never as text — `now_iso` writes the host's local time with its offset, so a string
compare against a UTC cutoff moved the window's edge by that offset.

## Execution claims a run makes about itself (`readmodels/claims/audit`)

A run narrates in `say` and `note`, and that narration is composed BEFORE any observation of
the effect it describes exists — so it is not evidence of itself. `audit.audit(run_dir)`
puts a run's prose beside its own canonical action/observation records and gives every effect
the prose claims one of three verdicts:

- **supported** — a recorded invocation of that channel at or before the claiming turn TOGETHER
  with its recorded, non-failing outcome. Both halves are required: an invocation whose
  observation never arrived evidences an attempt, not an effect. A claim rests on the call its
  prose rode on when that is one of the channel's, else on the newest such call. One recorded
  pair supports ONE claim, so prose asserting several effects over a single call does not read as
  several proofs.
- **unsupported** — no such pair, AND the claim's channel is one the engine dispatches in full
  (file, report and question effects), so these records are the whole story for it. Or the
  recorded SEND the claim rests on was refused by its transport — a fact these records
  hold in any channel, and the reason names that refusal, never a coverage it does not have.
- **uncovered** — the claim names a channel an effect can also take where this log never
  reaches: a message, an image, a search, and no recorded attempt settles it. Nothing is
  concluded either way, and the row says the records do not observe that channel.

A message claim is judged per ATTEMPT (`readmodels/claims/transport`): only a call whose verb is
a send (`send`, `post`, `push`, never with `--help`) is evidence that something was sent — a
`mail read` or `mail list` is not — and that send's own outcome says what became of it: a
failing exit, a printed usage, or a JSON answer saying it did not go is REFUSED, anything else
DELIVERED. The arguments are read to judge the verb and never served.

The third verdict is the point. A missing record is evidence about the records, never about the
world, so this reading never states that an execution did not happen; the payload carries its
own `coverage` statement naming which channels it settles and which it only reports on. Beside
the claims it carries the `rejections` chronology — every schema refusal and rejected call in
the order the records hold it, with its index — because prose that withdraws a claim has also
been seen denying refusals that really occurred, and prose cannot remove a row from that list.
What it keeps is bounded metadata: the channel, verdict, reason, turn, the matched call's kind
and name, and a clipped quote screened through the house redaction vocabulary — never a request
body and never a credential value. `records` says how much prose and how many invocations were
read, so a payload with no claims cannot be mistaken for a reader that parsed nothing.

Scope: one run's own transcript. A child run's records are that run's, and auditing it means
auditing that run.

## The claim judge's own record (Stats tab → Judge evals)

The claim audit above checks what a run SAYS about itself; the claim verifier checks what a
finish's accounting marks `met` (docs/architecture.md, "Checking the claims") — and the verifier
in turn is checked here. `GET /api/judge-evals` serves every objection the judge raised
(`rsched judge-evals collect` gathers them into `.control/judge-evals/`) with the claim, the
objection, the finish summary and what the run did next — conceded the line, or re-asserted it
over the objection. A person labels each case on the **Judge evals** panel
(`static/views/stats-judgeevals.js`, `POST /api/judge-evals/label`): `judge was right`, `run was
right` or `unclear`. The panel heads with the tally and each judge model's newest score from
`rsched judge-evals score`. Operator-only, like the other fleet reads: a case quotes another
run's record, so the routine token is refused (`web/app.ROUTINE_TOKEN_DENIED_READS`), and the
served case leaves out the tail and action record the scorer re-asks with.

## Disuse: `rsched census`

Every measurement above asks whether a feature works; none asks whether anything USES it.
`rsched census [--days 60] [--json]` (`src/rsched/cli/census.py`, read-only) reads the retained
transcripts of every routine and conversation, the health stream, and every `routine.yaml` —
routines', conversations' and detached background tasks', since `kind` and `playbook` live only in
a conversation's and `owner` only in a task's — and reports per name a count and the number of
distinct subjects: action kinds landed, side fields used, top-level config keys, `capabilities`
values, health events written. Each known vocabulary — `actionschema.KINDS`,
`actions.SIDE_FIELDS`, `config.routine.TOP_KEYS`, `health.vocab.EVENTS` — also gets its explicit
**never used** list for the window.

Two vocabularies need care to be measurable at all. An ALIAS kind (`websearch`, `code_search`,
`engine/actions/kindaliases.py`) is rewritten into the util call it spells before anything is recorded,
so its landed `assistant_action` EVENT carries `spelled: <alias kind>` beside `turn` and `phase`
(never in the payload, so the model's own history is the util call alone); the census counts that
mark under the alias kind, and `util` still counts every util call however it was written. And
`TOP_KEYS` leaves out `config.routine.RUNTIME_FIELDS` — `dir`, `deliberation`, `tuning`, which the
loader fills and no writer puts in a `routine.yaml` — so the loader reports one found there as an
unknown key instead of the census listing it as a key nobody uses.

Run it before adding to a feature: building onto something nothing exercises is how unused
machinery accretes. A feature at zero for 60 days is a removal candidate for the operator to
decide — the census reports it, it never removes anything.

## Who reads the flags

A routine's development view (the health banner and the one-click revert, with the production
routine page's one development line turning summons while a flag stands) and **routine-improver's
target ORDER**: its `orient` stage attaches the same two window medians and the same 1.5×
ratio to every candidate, and `select-targets` puts the flagged ones first, most-moved
first. That is what the flags are for — a sweep spends its hour where the numbers moved,
and this is the only place on the instance that compares a routine against its own past.

## Follow-ups

- Auto-revert by the routine-improver (act on a flag instead of ordering its sweep by it)
  is deliberately out of scope — flag-first until the heuristic has earned trust.
