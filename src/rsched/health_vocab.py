"""The health stream's VOCABULARY — every event name `log_health_event` may write, as data.

`EVENTS` is the list every reader of `.control/health-events.jsonl` is keyed on: the audit
recipe's evidence stage, the `health-events` util's `--event` filter, `readmodels/health_stream`'s
folds. tests/test_health_events.py checks it against the real call sites in BOTH directions, so an
event written and documented nowhere — `prompt_oversize_shrunk` was read by nobody for weeks
that way — fails the suite instead.

It was the header enum of `health_events.py` until 2026-11-09, when that file reached the size
bar and an event could no longer be added to it at all. A list in a docstring cannot be split; a
tuple can, so a family that outgrows this file moves to a module of its own and is joined here.

What each event MEANS, one paragraph per event (the payload keys it carries are named there):

oversize_state_file: the run-end autocommit left a file OUT of the routine's own repo because it
exceeds `engine/autocommit.OVERSIZE_BYTES` (detail names path and size). The file stays on disk
and the run's work is untouched; what it never becomes is a git blob in a repo the instance
mirrors and pushes — one 223 MB inventory once blocked every library push for days.

commit_failed: a commit into a repo the instance versions did not land (`libgit.commit`) — a
routine's run-end autocommit, a web edit, a boot seed sync, a migration, the recipe snapshot.
routine = the repo's directory name (a routine's slug; the library's own directory name for the
library), run_id = the run whose autocommit it was, else empty. Carries `repo`, `step` (add ·
commit) and, when git's index lock stood in the way, `lock_age_s`; detail says why the lock was
kept (`gitlock.IndexLock.kept_because`). The files stay on disk and the next commit that lands
takes them, so nothing is lost; what is lost until then is the history. Before this event a
stale lock made EVERY later commit in that repo fail the same silent way: on 2026-09-30 the
migration record said 0 failed while two routines' edits sat staged under one.

backup_stale: no snapshot has COMPLETED for `daemon/backup_watch.STALE_AFTER_DAYS` (3), or an
attempt begun after the last completion (`deploy/backup.sh` stamps start and finish on the share)
outlived `ATTEMPT_BOUND_HOURS`, so a killed night is reported the morning after. routine and run_id
are empty: an instance fact. Filed at most once a day while it holds; no readable stamp claims
nothing (an unmounted share reads as unknown, never as stale). F602: the unit failed every night
2026-09-12 to 10-01 and nothing in this product read backup state. The other half of that fix is
the unit's own `OnFailure=` push, which still works when this daemon is down.

ungated_write: a run holding `shell` ran a command whose SHAPE may have written, and no
file-action gate saw it (D158's deliberate hole; `engine/shellwrite.py` holds the shapes).
routine/run_id name the run, `turn` the first such turn, detail the command's first 200 chars.
ONE row per run, not per command — a run working in a repo makes dozens of write-shaped calls,
and the per-call record already exists on every observation the marker rode; what this event
answers is WHICH RUN to open. It is not blocked work, so it is deliberately absent from
`readmodels.health_stream.BLOCKED_EVENTS`: nothing was prevented, the writes happened. R2654:
for two years this marker's only consumer was its own test, so the bypass D158 accepted came
without the accountability it was traded for.

wrong_turn_detected: a turn came back WELL-FORMED AND WRONG, and the engine saw it
(`engine/wrongturn.py`, R2652). Carries `reason` (schema_rejected · repeat_invalid ·
attempts_exhausted · action_repeat · action_cycle · varied_failures — the last two from
`engine/loopshape.py`), `turn`, `model` and `effort` as structured fields, plus
`streak` on a repeat. `repeat_invalid` is the correction that taught nothing — the identical
invalid reply inside ONE turn, or a rejection this run already earned at an EARLIER turn (F736,
`engine/schemamemo.py`, which is also what stops that retry being the identical ask). It exists
because `engine/degrade.py` — documented as "when a turn comes back WRONG" — carries four nets
that ALL fire on a turn which failed to ARRIVE; a reply that arrives whole and is wrong is, to
that ladder, a success recovered on the next attempt, traced only by a transcript `error` event
and two per-run counters, so the FLEET rate was readable nowhere. ONE row per (reason, turn): a
turn rejected three times is one wrong turn. The EVENT still changes no effort, model or attempt
budget; the rows are the `(turn, effort-that-sufficed)` corpus the effort ladder rests on.
Deliberately NOT in `health_cooldown.REPEAT_COOLDOWN_HOURS`: a rate suppressed by the hour is
not a rate. Read by cause on Stats (`readmodels/wrong_turns`), NOT on the blocked-work fold:
the turn is re-driven and its run goes on, so nothing due failed to happen (2026-11-19).

git_lock_cleared: a provably stale `index.lock` was removed before a write (`gitlock`: the commit
lock was held, no git process worked there, it was empty and older than `gitlock.STALE_AFTER_S`).
Carries `repo` and `lock_age_s`. Nothing failed, so it is not blocked work; a run of them is
something killing git mid-write — a stalling disk, the OOM killer, a container stopped mid-commit.

util_killed: a child command the engine ran — a util, a routine `script` or a `shell` command —
was stopped by a SIGNAL (engine/executor). Carries `kind` (util · script · shell), `util` (its
name, or the head of the command), `signal` and `children_vm_hwm_kb` (this run's high-water memory
across all its finished children — an upper bound on the one that died). Inside the container a
signal 9 is the cgroup OOM killer, and the engine SURVIVES it: the run reads an ordinary failed
command and carries on, which is why five such kills on 2026-09-14 and 09-17 (anon-rss 1.86-2.05
GB in /var/log/kern.log) left no trace in this stream at all. A run of them on one util is a util
that does not stream what it reads.

prompt_oversize_shrunk: a composed prompt exceeded the model's window and the window guard shrank
the run's local view to fit (engine/window.py). The turn survives — what it marks is a run whose
context is silently truncated: a routine that has outgrown its model or its state files.

prompt_floor_over_window: the same condition at BOOT, before any provider rejection — the floor
already exceeds the window, so the engine's FIRST act is a hard compaction that drops the middle
to whatever fits and states the loss in the run's own prompt and transcript. The run starts with
less context rather than not at all (D223, engine/promptfloor.py). `elided_messages` and
`after_tokens` say how much it cost; `fits: false` marks a floor no compaction could rescue,
whose first completion will still be refused for length.

scheduler_tick_error: a scheduling pass raised, so whatever it owed is late. routine = `(daemon)`
for a WHOLE pass — the scheduler loop, the boot rescan, or a manager's pass that died before any
item and so names the manager, not a key (PassGuard); otherwise the ITEM one manager's pass could
not service (ItemGuard). One row per episode, cleared by the next success (daemon/tickguard.py).

cache_read_degraded: a finished run's prompt-cache READ SHARE fell below half — it re-wrote its
prefix every turn (1.25x) instead of re-reading it (0.1x), a 12.5x multiplier on the same work.
Carries `cache_read_share`, `cache_read_tokens` and `cache_write_tokens` as structured fields,
because the question it answers ("is any transport doing this, and since when") has to be
filterable. It is emitted at all only because NOTHING ELSE shows it: the reads stay (the static
prefix still hits), the token count FALLS, and the cost is carried by a subscription's weighting
rather than a visible bill — which is how September 2026 ran four days that way and burned a
weekly limit. An endpoint reporting no cache traffic at all is silent, not degraded.

cost_trend_degraded: a finished routine's LAST runs are clearly worse than the ones before them —
the routine page's regression heuristic (readmodels/run_health, same thresholds) keyed on TIME
rather than on recipe version, evaluated at run end. Carries `window` and the two medians it
compared (`turns_median_*`, `volume_median_*` — volume being the whole context processed, which is
what a run costs) and the fail rates. The version-keyed flag beside it moves only when THIS
routine's recipe moves, and the most expensive regressions move no recipe at all: a library RULE
revision lands on every holder at once (error-recovery on 30 routines 2026-09-16, web-research on
136 09-18), and self-audit's weekly medians went 49,409 tokens / 87% ok to 338,024 / 43% under no
recipe change of any kind while nothing on the instance said a word. Emitted per finished run while
the comparison holds, so a run of them on one routine is the regression and their end is the new
normal.
  WHOSE regression it is, is decided before the row is written (`readmodels/trend_attribution`,
F568): the same window is read across the fleet, and `scope` carries the verdict — `host` (≥3
comparable routines ran it and a strict majority degraded together), `routine` (comparable ones
ran it and did not), `unattributable` (fewer than 3 comparable routines, so neither verdict is
available), riding with `peers_compared`, `peers_degraded` and `fleet_share`. A `host` row
carries NO `routine` — `backup_stale`'s idiom for an instance fact — and names where it was read
in `detected_on`; that empty key is also what makes one condition of the box file ONE finding,
since the cooldown keys on (event, routine). A host-wide outage on 2026-09-27/28 filed three rows
naming three routines for one problem with the host (F574), which an operator read as three
accusations. The degradation is reported under all three verdicts: attribution changes only who
is named and what the sentence claims.

model_failover: one rung of a role's fallback chain failed hard mid-turn and the next one served
the turn (engine/degrade.py). The run finishes `ok` — the chain absorbed it — so nothing else
downstream ever says the primary stopped serving: between 2026-09-12 and 09-22 that happened 123
times across 28 runs and was found by reading transcripts days later. Carries `model` (the chain
HEAD, the key a sweep groups by), `from_model`, `to_model` and `reason` (rate_limit · auth ·
refusal · empty · server · other) as structured fields, because "why is the fleet off its primary
today" has to be answerable by a filter rather than by 300 characters of prose in `detail`.

model_chain_exhausted: a role's WHOLE fallback chain was unusable mid-turn — no member reachable
either way: ahead of the failure all failed hard or are cooling, behind it all are cooling or out
of an allowance no cooldown restores (engine/degrade.py, F491). Carries `model` (the chain HEAD,
the key a sweep groups by), `last_model` (the member that failed last) and `cooldown_s` as
structured fields, plus `chain_members` (per member: name, whether COOLING, the seconds left, and
whether its failure was DURABLE — an allowance, not a cooldown) and `not_cooling`, the count
usable at that moment. Those separated the two cases the event conflated: a chain genuinely all
down, and one abandoned forward past a lapsed mark; the last-resort reach-back now TAKES the
second, so a non-zero `not_cooling` means durable refusals, or a bug in it. Measured earlier: over
ten days 13 of 23 exhaustions, and all six of one day's, fired while the HEAD's cooldown had
expired 344 s to 11,759 s earlier — by differencing timestamps against COOLDOWN_S, which a
provider-lengthened `Retry-After` makes impossible. It
exists for the same reason cache_read_degraded does: the per-run cost of a cooling primary is
INVISIBLE. The chain absorbs it, the run finishes `ok`, and the tax is paid in wall-clock and
tokens that no signal reports — on 2026-09-16, 11 of 13 fleet runs opened with "All credentials
for model gpt-6-astra are cooling down", all 13 finished ok, and the health stream held one
unrelated event. A single event is one provider hiccup; a run of them on one `model` is a primary
that is not serving the fleet.

model_window_corrected: a completion 400'd with a context-overflow whose provider-stated maximum
is SMALLER than the catalog entry's configured window — the config lies, the run's window guard
shrank its local view to the provider's figure, re-clamped and retried (engine/completion.py,
F278). detail names the entry to correct; the run survives, but every such event is a standing
config defect an audit should surface.

model_role_cleared: a routine PATCH's `models` map DROPPED a role the stored config had, so the
role now names NOTHING — the opposite of `rolecatalog.roles_problem`, where it names a model the
catalog lacks (`web/patch_bindings.py`). routine = the slug, run_id empty: a console edit happens
in the daemon, not a run. Carries `role` and `model`, the role dropped and the catalog name it
held, as structured fields because the question it answers ("which roles has this fleet silently
lost, and when") has to be filterable; one row per dropped role. The clear still SUCCEEDS — a
wholesale REPLACE is what makes "clear a role" expressible at all; what this closes is the
DETECTION hole. An `uncensored` role lost this way is a FAILED run, not a degradation: with no
uncensored target a classifier refusal advances a chain whose members carry `fallbacks: []` and
`engine/degrade.py` raises. Until this event the only detector was the residue-shaped
`_orphan_uncensored_effort` check in `config/routine_scrub.py` (its docstring holds the two
measured losses), which needs a vestigial `efforts.uncensored` key to have survived the same
edit; this fires whether one did or not. Two limits: the row is written where the drop is SEEN,
before the appliers that can still refuse the patch over a later field, so a refused mixed patch
can leave one for a clear that never landed; and it watches the ROUTINE patch writer, so a
conversation's own models door (`web/api_conversation_config.py`) files nothing.

run_canceled: a user-requested abort killed the engine before it could write its own finish (same
payload shape as orphaned_run, which is reserved for genuine crashes).

finish_gate_failed: the finish GATE raised, and the run finished anyway on its own authored
summary (engine/finishstands.py, F658). It is the third possible outcome of a finish and must stay
distinguishable from the other two: a gate that RAN and rejected defers and is recorded in the
transcript as a deferral, and a gate that killed the engine was `orphaned_run` with rc=1 — which
is what this event exists to stop, after one on 2026-10-09 cost a run that had already shipped two
gated releases its summary, its status and its result.md. `detail` carries the exception and the
innermost frame; `status` is the status the finish claimed and kept. A row here means the guards
did NOT run, so nothing about that finish was checked.
  The OPTIONAL `build_skew` field names the cause where it is knowable: a held object from the
build the run booted with meeting code loaded from a newer one on disk — a release that landed
mid-run, not an engine bug (F677, `engine/buildskew.py`). The instance's first three rows of this
event (2026-10-12, 07:34-08:26) were all that case and said only `AttributeError: 'GrantPolicy'
object has no attribute 'jobs_on'`, which sent nobody to the release 11 minutes earlier that
caused them; the sentence now rides `detail` too, so a reader of the stream alone sees it.

observation_render_failed: a renderer RAISED on a live turn and the run read the raw result rather
than ending (engine/obs_floor.py) — an engine defect; detail names kind, exception and frame.

Both of those close-out events carry two OPTIONAL structured fields the reap fills in: `rc` (the
engine process's exit status — negative means it died on that signal, so rc=-9 is a SIGKILL) and
`vm_hwm_kb` (its peak resident memory, F348). They are fields rather than prose because the
question they answer — "did anything die by signal in this window?" — has to be answerable by a
filter. It was not: the five rc=-9 deaths of 2026-09-01 were all recorded, but as `run_canceled`
with the signal buried in `detail`, so a health sweep looking for failures read the window as
clean (F422, whose premise — "rc=-9 emits no health-event" — was wrong; what it could not do was
FIND them). Absent on every other event: only a close-out has a process to report on.

They also carry `cause` (F480), the one word for WHY the process is gone: `user_abort` ·
`oom_kill` (rc=-9) · `signal_kill` (another signal) · `engine_crash` (non-zero exit) ·
`no_finish` (clean exit, no finish) · `daemon_restart` (a shutdown mark) · `parent_kill` (a
parent killed this child) · `container_recreated` (pid 1 YOUNGER than the run's last sign of life
— this tree was replaced under it, R2928) · `daemon_died` (pid 1 older: the container lived, the
daemon alone went) · `unknown` (nothing established one, not even /proc). An ENGINE abort's row
carries it too (F751). The live reap derives it from `rc`; the BOOT reap, having no rc, sets it
explicitly — the previous code filled that vacuum by asserting one, writing "orphaned by daemon
restart" over every dead-pid run whether a restart had happened or not, which sent three
investigations (F480, R1501, R1515) at a working drain.

fire_refused: a fire produced no run. run_id empty (no run was created). Makes a routine
that goes chronically un-fired visible to audit consumers instead of only a log.info line.
WHICH refusals are logged depends on the CAUSE, not on the fire reason:

  - overrun (still active from a prior run) and draining (quiescing for a self-update restart)
    are logged for the SCHEDULED (cron) path only — a resume, trigger, manual or lane fire
    overruns legitimately and would spam the stream;
  - a STALE MODEL ROLE is logged for EVERY fire reason, because it is a broken config rather
    than a collision: no run of that routine can start until the name is fixed, and the detail
    carries the operator-facing sentence naming the role (F643, rolecatalog.roles_problem).
    Only `models.main` refuses a fire (daemon/runner.FIRE_BLOCKING_ROLES) - the loop resolves it
    on turn one, while a stale `tool_call`/`uncensored` may never be resolved at all and is
    reported by `rsched validate` rather than taking a working routine dark.

A deliberate global PAUSE is NOT this event: the scheduler skips those fires earlier — an
intentional operator action is never logged as a refusal. Nor is `enabled: false`, the
operator's own off switch.

fire_paused: a routine's own DUE fire was skipped because global scheduling is paused. routine =
the slug, run_id empty, carrying `cron` and `next_fire`, because the COST of a dropped fire is
the cron interval and not the pause. `daemon/pause_skip.py` writes it, and a scheduled lane's
`lane_fire_paused` the same way (that family: `src/rsched/health_vocab_lanes.py`). Nothing makes
such a fire up — nor one missed while the daemon was down (D237, operator 2026-11-05: a missed
fire is skipped whatever the cause), so `fire_catchup`, `lane_fire_catchup`, `lane_catchup_declined`
and `routine_catchup_declined` are retired: older rows still in the stream are history that no
reader keys on. oneshot_skipped is the same rule for a one-shot (`daemon/schedule_once`): due
while paused or while the daemon was down, it is consumed unfired; `reason` says which.

wizard_build_degraded: a new-routine build's stage-generation pipeline failed hard and
the routine was scaffolded from the verbatim pattern (run_id empty — builds happen in
the daemon, not a run; detail carries the failure cause, F197).

migration_due_soon / migration_expired: a `MIGRATION(expires=)` declaration entered its 21-day
window, or passed it (`daemon/marker_watch`, F702) — routine and run_id empty, both carrying
`markers` and the date. An expiry reds every gate on this host; the lead time had no reader.

run_corrected: a run that ended NOT-OK was resumed and finished `ok`, so its earlier endings here
are superseded (`rsched/runcorrection.py`, F637/F703). Carries `superseded`, the event names it
resolves. The originals STAY — a correction supersedes, it never erases.

obligation_overdue: what a person asked of a routine or approved has stayed open in its
`state/obligations.json` past `obligations.OVERDUE_DAYS` (`daemon/owed_watch`) — one row per
routine per day, `obligations` how many, detail naming each and what the last run left.

item_dropped_live: a finding/decision self-audit's report.json carried open or in_progress was
rewritten out of it (`daemon/item_record_watch`); `items` names them. The index keeps it live.

process_overhead_high: a routine's median `process_share` over its last runs reached the bar —
its runs go mostly to its own process (`engine/overhead_alarm`, `median`/`threshold`/`runs`).

library_doc_unreadable: a document in the live library no longer parses — a workflow pattern
whose Python is invalid, so everything materialized from it fails (`daemon/library_watch`,
`docs` how many, the detail naming each file and its first problem). The boot seeder restores
only a MISSING seed doc, so a corrupted one stays corrupted and silently: a kind-rename
migration once rewrote prose words inside three patterns' import lists, and `converse.py` is
the one every conversation is materialized from — `POST /api/conversations` answered a bare
500 for a day and a half and no row anywhere said why. One row per library HEAD while it is
broken (the watcher's own marker latches it), so a restart does not re-file what still stands.

child_recipe_unavailable: a child run asked for a library workflow pattern that could not be
materialized, so it got the BUILTIN fallback instead (`engine/childrun.materialize_to_disk`,
`recipe` the pattern asked for, the detail naming it and the exception). The child still runs,
and the degrade was only ever a one-line aside in the parent's observation: a routine that
asked for a specialised harness gets the generic one and nothing fails. Since one unparseable
pattern degrades every spawn that names it — fleet-wide and silently, for as long as the
library stays broken — the drop is recorded where the fleet's incidents are read.

hook_stream_diverged: the two readings of "what one-shot fires next" disagree — the request
spool, which is what the daemon FIRES, against the hook stream's fold, which is what the week
strip now SERVES after the D152 read switch (`hooks/scheduleparity`). `only_in_spool` counts
armed requests the fold cannot see (its arming write is best-effort, so it failed); that fire is
served anyway, from the spool — the floor that keeps the switch from losing one. `only_in_stream`
counts pending rows the spool no longer holds (a `fired`/`cancelled`/`skipped` row never landed),
and that one IS visible: the strip draws a fire that cannot happen, because the stream decides
and the order chose a phantom with its id filed over a silent suppression. The detail names the
ids as `<slug>/<request id>`, the one identity both stores share; routine and run_id are empty:
an instance fact. What FIRES is unaffected — the daemon consumes the request file.

answer_undelivered: an operator's ANSWER that no run will ever read has waited longer than
`daemon/owed_watch.UNDELIVERED_DAYS` — its conversation finished during the turn it was filed
in, or its routine is off, retired or has no clock (`readmodels/answer_pickup`). One row per
routine or conversation per day, `answers` how many, the detail naming each qid; the Decisions
page lists the same rows as UNDELIVERED with deliver / settle.
"""

from __future__ import annotations

from . import health_vocab_lanes

#: Every name `log_health_event` may write — this file's own JOINED with each moved family's.
EVENTS: tuple[str, ...] = (
    "run_failed",
    "budget_exhausted",
    "run_partial",
    "orphaned_run",
    "run_canceled",
    "oversize_state_file",
    "prompt_oversize_shrunk",
    "fire_refused",
    "wizard_build_degraded",
    "model_window_corrected",
    "util_killed",
    "finish_gate_failed",
    "observation_render_failed",
    "tool_param_salvaged",
    "cache_read_degraded",
    "cost_trend_degraded",
    "model_failover",
    "model_chain_exhausted",
    "fire_paused",
    "scheduler_tick_error",
    "migration_due_soon",
    "migration_expired",
    "library_doc_unreadable",
    "child_recipe_unavailable",
    "commit_failed",
    "git_lock_cleared",
    "backup_stale",
    "obligation_overdue",
    "ungated_write",
    "boot_reaped",
    "wrong_turn_detected",
    "run_corrected",
    "prompt_floor_over_window",
    "item_dropped_live",
    "oneshot_skipped",
    "process_overhead_high",
    "postdeploy_failed",
    "answer_undelivered",
    "hook_stream_diverged",
    "model_role_cleared",
    *health_vocab_lanes.EVENTS,
)
