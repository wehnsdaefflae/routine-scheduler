"""The health stream's vocabulary: every event `log_health_event` may write, as ONE table.

`EVENTS` is the list every reader of `.control/health-events.jsonl` filters on, and each entry
says what a row means, which structured keys it carries, and how a reader must treat it —
blocked work, a standing condition, repeat-governed.
`tests/policy/test_health_event_vocabulary.py` holds the table to the real call sites in both
directions, so an event written and documented nowhere, or a payload key no entry declares, fails
the suite instead of being read by nobody.
"""

from __future__ import annotations

from dataclasses import dataclass

#: A blocked-work row whose every filing is a distinct thing that happened: its magnitude is a
#: count.
INCIDENT = "incident"
#: A blocked-work row that says one fact stayed true: its magnitude is the span it has stood for.
STANDING = "standing"

#: What an event's `routine` field names, by the word the blocked fold serves it under. An id says
#: nothing about itself, so the event has to: `routine` (or a conversation), a `lane` id, a `repo`
#: by its directory name, an `item` some daemon pass was servicing (a routine, a lane, a
#: connection; `(daemon)` or `(library)` where it was no single one), or `instance` — the field
#: is empty.
SUBJECT_KINDS = ("routine", "lane", "repo", "item", "instance")


@dataclass(frozen=True)
class Event:
    """One event name's contract with every reader of the stream.

    `doc` says what a row means, who files it and what `routine`/`run_id` hold. `fields` are
    the structured keys it may carry beside the common five (ts, event, routine, run_id,
    detail). `blocked` is the console's label when the event means WORK THAT WAS DUE DID NOT
    HAPPEN, and marks it as blocked work. `standing` marks a blocked event whose writer latches
    to one row a day while one fact holds. `cooldown_h` keeps a second filing for the same
    routine quiet for that many hours. `subject` is one of `SUBJECT_KINDS`.
    """

    doc: str
    fields: tuple[str, ...] = ()
    blocked: str = ""
    standing: bool = False
    cooldown_h: float | None = None
    subject: str = "routine"

    def __post_init__(self) -> None:
        if self.subject not in SUBJECT_KINDS:
            raise ValueError(f"unknown subject kind {self.subject!r}")
        # Only a blocked row has a magnitude to put a unit on.
        if self.standing and not self.blocked:
            raise ValueError("a standing event must be blocked work")
        # The blocked fold reads each row's magnitude off the rows themselves: a suppressed
        # incident is a fact uncounted, a suppressed standing row a span cut short.
        if self.cooldown_h is not None and self.blocked:
            raise ValueError("a blocked-work event is never cooled down")


#: What an abort adds to the ending it forced (`engine/finish/closeout.abort_fields`).
_ABORT = ("actor", "cause", "unseen_s")
#: What the reap knows about the engine process it closed out: its exit status (negative is the
#: signal it died on), its peak resident memory, and the one word for why it is gone.
_PROCESS = ("rc", "vm_hwm_kb", "cause")

EVENTS: dict[str, Event] = {
    # ---- what became of a DUE FIRE, decided before any run exists ---------------------------
    # No name here makes a fire up: a missed fire is skipped. A stream may still hold rows
    # named `fire_catchup`, `lane_fire_catchup`, `lane_catchup_declined` or
    # `routine_catchup_declined`; nothing writes them and no reader keys on them.
    "fire_refused": Event(
        "A fire produced no run; run_id is empty. An overrun (the routine is still active) or "
        "a draining daemon is filed for a SCHEDULED fire only — a resume, trigger, manual or "
        "lane fire overruns legitimately. A stale `main` model role, and an `isolation` no run "
        "can have, are filed for every fire reason: no run of that routine can start until its "
        "config is changed. A background task and a lane member are retried at every tick, so "
        "theirs is filed once a day. A global pause and "
        "`enabled: false` are the operator's own acts and are never this event.",
        blocked="a fire produced no run — the routine was still active, the daemon was "
                "draining, its `main` model role names a model the catalog no longer serves, or "
                "it is set to run where this instance cannot run it (`isolation`)"),
    "lane_fire_refused": Event(
        "A due scheduled lane fire armed nothing because the lane's previous chain is still "
        "in flight. routine = the lane id, run_id empty. One overlap is benign; a run of "
        "them is a wedged chain starving the lane.",
        blocked="a due lane fire armed nothing — the previous chain is still in flight",
        subject="lane"),
    "fire_paused": Event(
        "A routine's own due fire was skipped because global scheduling is paused "
        "(`daemon/missed_fires`). routine = the slug, run_id empty; `cron` and `next_fire` say "
        "what the dropped fire costs, which is the cron interval and not the pause. Nothing "
        "makes a skipped fire up.",
        fields=("cron", "next_fire"),
        blocked="a due fire was skipped because scheduling was paused — it is gone, not "
                "deferred, and the routine next runs on its cron"),
    "lane_fire_paused": Event(
        "A scheduled lane's due fire was skipped because global scheduling is paused — "
        "`fire_paused` for a lane. routine = the lane id, run_id empty.",
        fields=("cron", "next_fire"),
        blocked="a due lane fire was skipped because scheduling was paused — the fire is "
                "gone, not deferred, and the next one is a full cron interval away",
        subject="lane"),
    "fire_missed": Event(
        "A routine's own fire came due while the daemon was down, read at boot from the fire "
        "table the previous process persisted (`daemon/missed_fires`). routine = the slug, run_id "
        "empty, `due` the missed time. Recorded, never made up.",
        fields=("due",),
        blocked="a due fire came while the daemon was down — skipped, never made up; "
                "the routine next runs on its cron"),
    "lane_fire_missed": Event(
        "A scheduled lane's fire came due while the daemon was down — `fire_missed` for a "
        "lane. routine = the lane id, run_id empty.",
        fields=("due",),
        blocked="a due lane fire came while the daemon was down — skipped, never made up; "
                "the next one is a full cron interval away",
        subject="lane"),
    "oneshot_skipped": Event(
        "A one-shot came due while scheduling was paused or the daemon was down and was "
        "consumed unfired (`daemon/managers/schedule_once`); `reason` says which (paused · "
        "down), `fire_at` when it was due.",
        fields=("reason", "fire_at"),
        blocked="a one-shot came due while scheduling was paused or the daemon was down — it "
                "was consumed unfired, never made up"),
    "fire_gate_failed": Event(
        "The ADMISSION gate raised and the fire ran anyway (`scheduling/gates/admission`): a "
        "gate that cannot establish its answer has not answered `no work`, so the fire is "
        "admitted and this row says nothing judged it. detail carries the exception. A user "
        "abort of the gate is `run_canceled`, not this."),

    # ---- a lane's chains --------------------------------------------------------------------
    "lane_chain_done": Event(
        "A sequential lane chain ran to its end (`daemon/lane_chains`). routine = the lane id — "
        "opaque: resolve it against the lane store, never by its prefix — run_id = the chain "
        "record id, detail = how many arm-time members ran, were skipped, were not-ok, went "
        "unreached. The chain's only durable record, and a scheduled lane's HEARTBEAT: its "
        "absence across a schedule period means the lane starved.",
        fields=("stopped_by",),
        subject="lane"),
    "lane_chain_stopped": Event(
        "A sequential lane chain ended early, so its remaining members never ran. Same shape "
        "as `lane_chain_done`; `stopped_by` is the run id of the member whose not-ok ending "
        "closed it, which is what a later `run_corrected` of that run is resolved against.",
        fields=("stopped_by",),
        blocked="a lane chain ended early, so its remaining members never ran",
        subject="lane"),
    "lane_chain_member_skipped": Event(
        "A chain named a member that is not a routine in any home. routine = the member slug, "
        "detail names the lane and whether the chain stopped or continued past it. A member "
        "the user switched off, or one that retired on its final goal, is a deliberate skip "
        "and files nothing.",
        blocked="a chain named a member that is not a routine in any home"),

    # ---- the daemon's own passes ------------------------------------------------------------
    "scheduler_tick_error": Event(
        "A scheduling pass raised, so whatever it owed is late (`daemon/tickguard`). routine = "
        "`(daemon)` for a whole pass — the scheduler loop, the boot rescan, a manager's pass "
        "that died before any item — otherwise the item one manager could not service. One "
        "row per failure EPISODE, cleared by the next success.",
        blocked="a scheduler tick raised — whatever that tick owed is late",
        subject="item"),
    "boot_reaped": Event(
        "A boot closed out runs whose engine process was gone (`daemon/reap/boot_event`). "
        "routine = `(daemon)`; `orphans` how many were closed, `resumed` how many of those "
        "were re-opened, `pid1_started` when this process tree's init started — what tells a "
        "replaced container from a daemon that died inside a living one. A boot that reaped "
        "nothing files nothing.",
        fields=("orphans", "resumed", "pid1_started"),
        subject="item"),

    # ---- how a run ended --------------------------------------------------------------------
    "run_failed": Event(
        "A run finished `failed` or `aborted` (`engine/finish/closeout`); detail is its "
        "summary. An abort adds who asked and why.",
        fields=("resource", "limit", *_ABORT)),
    "run_partial": Event(
        "A run finished `partial` by the model's OWN choice, with budget to spare — the "
        "counterpart of `budget_exhausted`, kept apart so a fleet of authored partials does "
        "not read as starved.",
        fields=("resource", "limit", *_ABORT)),
    "budget_exhausted": Event(
        "A BUDGET ended the run: its reserved finish turn was spent, or the engine ended it "
        "itself. Filed whatever the finish status, which rides as `status` — a run that "
        "spends the reserved turn and still finishes `ok` was ended by a budget just as much. "
        "`resource` (turns · total_turns · wall_clock · tokens · cost) and `limit` say which.",
        fields=("status", "resource", "limit", *_ABORT)),
    "orphaned_run": Event(
        "A run's engine process is gone without having written its own finish, and nobody "
        "asked for that — a crash, a kill, a replaced container (`daemon/reap`). The reap "
        "closes the run out and reports the process.",
        fields=_PROCESS),
    "run_canceled": Event(
        "A user-requested abort ended the engine, or the run's admission gate, before it "
        "could write its own finish. Same shape as `orphaned_run`, which is reserved for "
        "deaths nobody asked for.",
        fields=_PROCESS),
    "run_stalled": Event(
        "The daemon ended a run that had written nothing for longer than the step it was in may "
        "take (`daemon/watches/stuck`): the engine was held inside that step, where it checks no "
        "limit of its own. detail names the step. The run's `orphaned_run` row, with cause "
        "`stalled`, is its ending and not a second fault."),
    "run_corrected": Event(
        "A run that ended not-ok was resumed and finished `ok` (`health/correction`); "
        "`superseded` names the events of that run it resolves. The original rows stay: a "
        "correction supersedes, it never erases, and readers compare stamps rather than "
        "treating the run as corrected once and for all.",
        fields=("superseded",)),
    "finish_gate_failed": Event(
        "The finish GATE raised and the run finished anyway on its own authored status and "
        "summary (`engine/finish/finishstands`) — distinct from a gate that ran and deferred, "
        "and from one that killed the engine. detail carries the exception and its innermost "
        "frame, `status` the status the finish kept; `build_skew` is set when the cause is a "
        "release that landed mid-run rather than an engine defect. Nothing about that finish "
        "was checked.",
        fields=("status", "build_skew"),
        blocked="a run's finish GATE raised instead of judging: the run finished on "
                "its own authored status and summary, unchecked"),

    # ---- the repos the instance versions ----------------------------------------------------
    "commit_failed": Event(
        "A commit into a repo the instance versions did not land (`libgit.commit`) — a run-end "
        "autocommit, a web edit, a boot seed sync, a migration, the recipe snapshot. routine = "
        "the repo's directory name, run_id = the run whose autocommit it was, else empty. "
        "`step` is add or commit; `lock_age_s` is set when git's index lock stood in the way, "
        "and detail says why it was kept. The files stay on disk and the next commit that "
        "lands takes them.",
        fields=("repo", "step", "lock_age_s"),
        blocked="a commit into a versioned repo did not land — the files are on disk and "
                "out of its history until a later commit takes them",
        subject="repo"),
    "git_lock_cleared": Event(
        "A provably stale `index.lock` was removed before a write (`git/indexlock`). Nothing "
        "failed, so it is not blocked work; a run of them is something killing git mid-write "
        "— a stalling disk, the OOM killer, a container stopped mid-commit.",
        fields=("repo", "lock_age_s"),
        subject="repo"),
    "git_setting_ignored": Event(
        "A repository's own config names an `origin` the engine was never given, and the "
        "engine's git does not follow it, because a run can write that file (`git/ownview`). "
        "Filed after a commit, once per URL. detail names it and the command that accepts it.",
        fields=("repo",),
        subject="repo"),
    "oversize_state_file": Event(
        "The run-end autocommit left a file OUT of the routine's repo because it exceeds "
        "`engine/finish/autocommit.OVERSIZE_BYTES`; detail names path and size. The file "
        "stays on disk — it just never becomes a blob in a repo the instance mirrors and "
        "pushes."),

    # ---- conditions the daemon's watches read -----------------------------------------------
    "backup_stale": Event(
        "No state snapshot has completed for days, or an attempt begun after the last "
        "completion never finished (`readmodels/backup_state`). routine and run_id are "
        "empty: an instance fact. An unreadable stamp claims nothing — unknown is never stale.",
        blocked="the nightly state snapshot is not current — the last attempt did not "
                "complete, or none has for days — so the instance is running unbacked",
        standing=True,
        subject="instance"),
    "migration_expired": Event(
        "A `MIGRATION(expires=)` declaration is past its date, which reds the release gate "
        "(`daemon/watches/migration_deadlines`). routine and run_id empty; `markers` how many, "
        "`expires` the earliest date.",
        fields=("markers", "expires"),
        blocked="a MIGRATION marker is past its expiry, so the release gate is red on "
                "files nobody touched: no release can ship until the converged "
                "migration code is deleted",
        standing=True,
        subject="instance"),
    "migration_due_soon": Event(
        "A `MIGRATION(expires=)` declaration entered its warning window — filed while there "
        "is still room to act. `markers` how many, `soonest` the nearest date.",
        fields=("markers", "soonest"),
        blocked="a MIGRATION marker expires within the warning window — the deletion "
                "is owed before that date, or it lands on whoever ships that day",
        standing=True,
        subject="instance"),
    "item_dropped_live": Event(
        "A finding or decision that self-audit's report carried open or in progress was "
        "rewritten out of it (`daemon/watches/item_records`); `items` names them. The "
        "item index keeps each one live.",
        fields=("items",),
        blocked="a live finding or decision was rewritten out of self-audit's report "
                "— the item index keeps it live, but self-audit's ledger lost its row"),
    "obligation_overdue": Event(
        "Something a person asked of a routine, or approved, has stayed open in its "
        "`state/obligations.json` past the overdue line (`readmodels/owed_work`). One "
        "row per routine per day; `obligations` how many, detail naming each and what the "
        "last run left.",
        fields=("obligations",),
        blocked="something a person asked of this routine, or approved, has stayed "
                "unfinished for over a week — every run answers for it and none has "
                "met it (engine/goals/obligations.py)",
        standing=True),

    # ---- a role's models --------------------------------------------------------------------
    "model_chain_exhausted": Event(
        "A role's WHOLE fallback chain was unusable mid-turn (`engine/models/fallback`): ahead "
        "of the failure every member failed hard or is cooling, behind it every member is "
        "cooling or out of an allowance no cooldown restores. `model` is the chain HEAD (the "
        "key a sweep groups by), `last_model` the member that failed last; `chain_members` "
        "says per member whether it is cooling, for how long, and whether its failure is "
        "durable; `not_cooling` counts the members usable at that moment. One row is a "
        "provider hiccup; a run of them on one `model` is a primary not serving the fleet.",
        fields=("model", "last_model", "cooldown_s", "chain_members", "not_cooling"),
        blocked="a role's WHOLE fallback chain was unusable — no model was "
                "reachable ahead of the failure or behind it, so the turn could "
                "not be taken: the detail names the chain head and the last model "
                "tried (engine/models/fallback.py)"),
    "model_failover": Event(
        "One rung of a role's fallback chain failed hard mid-turn and the next served the "
        "turn. The run finishes `ok`, so nothing else says the primary stopped serving. "
        "`model` is the chain head, `reason` one of rate_limit · auth · refusal · empty · "
        "server · other.",
        fields=("model", "from_model", "to_model", "reason")),
    "model_window_corrected": Event(
        "A completion was refused for length with a provider-stated maximum SMALLER than the "
        "catalog entry's configured window; the run shrank its view to the provider's figure "
        "and retried (`engine/models/overflow`). detail names the entry to correct — a "
        "standing config defect."),
    "model_role_cleared": Event(
        "A routine PATCH's `models` map dropped a role the stored config had, so the role now "
        "names nothing (`settings/patch_merge`). routine = the slug, run_id empty: a "
        "console edit happens in the daemon. One row per dropped `role`, with the catalog "
        "`model` it held. The clear still succeeds; the row is written where the drop is seen, "
        "so a patch refused over a later field can leave one for a clear that never landed.",
        fields=("role", "model")),

    # ---- a run's turns and its prompt -------------------------------------------------------
    "wrong_turn_detected": Event(
        "A turn came back WELL-FORMED AND WRONG and the engine saw it "
        "(`engine/loop/wrongturn`). `reason` is schema_rejected · repeat_invalid · "
        "attempts_exhausted · action_repeat · action_cycle · varied_failures; `streak` rides "
        "a repeat; `wire_schema` says whether the provider held that attempt to the contract "
        "— the two populations are not comparable; `action_line` is the rejected action's "
        "one-line rendering, screened and capped, absent when the reply was no action object. "
        "`action_evidence` is the END of a longer one, bounded, absent when the line already "
        "holds it whole — a refusal's evidence is routinely past the cap (what an `ask_user` "
        "card is missing lives after its options), and the rejected attempt survives nowhere "
        "else, the transcript keeping only the corrected retry. The LINE stays short because "
        "it is a match target for reminder regexes and rule triggers. "
        "One row per (reason, turn). Never cooled down — a rate suppressed by the hour is not "
        "a rate — and not blocked work: the turn is re-driven and the run goes on.",
        fields=("reason", "turn", "streak", "model", "effort", "wire_schema", "action_line",
                "action_evidence")),
    "tool_param_salvaged": Event(
        "A tool parameter that swallowed the ones written after it was put back before "
        "validation (`engine/actions/paramsalvage`). `carrier` is the field that swallowed, "
        "`fields` the names restored. One row per run; the action ran, so it is neither "
        "blocked work nor a wrong turn.",
        fields=("carrier", "fields", "turn", "model")),
    "observation_render_failed": Event(
        "A renderer RAISED on a live turn and the run read the raw result rather than ending "
        "(`engine/observations/floor`) — an engine defect; detail names kind, exception "
        "and frame."),
    "util_killed": Event(
        "A child command the engine ran — a util, a routine `script` or a `shell` command — "
        "was stopped by a SIGNAL (`engine/actions/callend`). The engine survives it and the "
        "run reads an ordinary failed command. `kind` is util · script · shell, `util` its "
        "name or the head of the command; `children_vm_hwm_kb` is the run's high-water memory "
        "across its finished children, an upper bound on the one that died.",
        fields=("kind", "util", "signal", "children_vm_hwm_kb")),
    "ungated_write": Event(
        "A run holding `shell` ran a command that WROTE inside its writable trees, past every "
        "file-action gate (`engine/actions/shellwrite`). The trees are walked either side of "
        "the command, so the row names what changed rather than what the text looked like. "
        "ONE row per run — it answers which run to open — with `turn` the first such turn. "
        "Nothing was prevented, so it is not blocked work.",
        fields=("turn",)),
    "prompt_oversize_shrunk": Event(
        "A composed prompt exceeded the model's window and the window guard shrank the run's "
        "local view to fit (`engine/models/overflow`). The turn survives; the row marks a run "
        "whose context is silently truncated.",
        fields=("model",)),
    "prompt_floor_over_window": Event(
        "The same condition at BOOT: the prompt's floor already exceeds the window, so the "
        "engine's first act is a hard compaction that drops the middle to whatever fits and "
        "states the loss in the run's own prompt and transcript "
        "(`engine/prompt/floor`). `elided_messages` and `after_tokens` say what it "
        "cost; `fits: false` marks a floor no compaction could rescue.",
        fields=("model", "window_tokens", "ceiling_tokens", "floor_tokens", "after_tokens",
                "elided_messages", "clamped_messages", "fits")),

    # ---- what a routine's runs cost ---------------------------------------------------------
    "process_overhead_high": Event(
        "A routine's median `process_share` over its last runs reached the fleet bar: its "
        "runs go mostly to its own process (`measures/overhead_alarm`).",
        fields=("median", "threshold", "runs"),
        blocked="a routine's runs go mostly to its OWN PROCESS — recipe reads, "
                "ledgers, notes, phase files, harness friction — rather than its "
                "task: the median share is over the fleet bar (measures/overhead.py)",
        standing=True),
    "cache_read_degraded": Event(
        "A finished run's prompt-cache READ SHARE fell below half: it re-wrote its prefix "
        "every turn instead of re-reading it. Nothing else shows it — the token count falls "
        "while the cost rises. An endpoint reporting no cache traffic at all is silent, not "
        "degraded.",
        fields=("cache_read_share", "cache_read_tokens", "cache_write_tokens"),
        cooldown_h=12),
    "cost_trend_degraded": Event(
        "A routine's LAST runs are clearly worse than the ones before them, keyed on time "
        "rather than recipe version and read at run end. `scope` says whose regression it is "
        "(`measures/trend_attribution`): `host` when comparable routines degraded together, "
        "`routine` when they did not, `unattributable` when too few ran to say. A `host` row "
        "carries NO routine and names where it was read in `detected_on`, so one condition "
        "of the box files one finding.",
        fields=("scope", "peers_compared", "peers_degraded", "fleet_share", "detected_on",
                "window", "turns_median_before", "turns_median_after",
                "volume_median_before", "volume_median_after", "fail_rate_before",
                "fail_rate_after"),
        cooldown_h=12),

    # ---- the deploy and the live library ----------------------------------------------------
    "postdeploy_failed": Event(
        "The post-boot deploy checklist failed (`daemon/watches/boot_checklist`). routine "
        "and run_id empty; `checks` names the failed checks, detail what each found. Once per "
        "process: each boot that served the wrong build is its own fact.",
        fields=("checks",),
        blocked="the post-boot deploy checklist FAILED — what this process serves, or "
                "what it can write or back up, is not what was deployed",
        subject="instance"),
    "library_doc_unreadable": Event(
        "A document in the live library no longer parses, so everything materialized from it "
        "fails (`daemon/watches/library`); `docs` how many, detail naming each file and "
        "its first problem. One row per library HEAD while it is broken.",
        fields=("docs",),
        subject="item"),
    "child_recipe_unavailable": Event(
        "A child run asked for a library workflow pattern that could not be materialized and "
        "got the BUILTIN fallback instead (`engine/children/build`); `recipe` is the "
        "pattern asked for. The child still runs, and one unparseable pattern degrades every "
        "spawn that names it.",
        fields=("recipe",)),
    "seed_declarations_stale": Event(
        "A live library doc's engine-read DECLARATIONS no longer match the seed's "
        "(`library/seed_declarations`, read at boot after the seed syncs). routine and run_id "
        "empty; `docs` how many, `keys` the declaration keys involved, detail naming each as "
        "`stale` (the values differ) or `missing` (the live copy declares none). A "
        "declaration only the live copy has is no divergence, and neither is a reworded "
        "assist `line`: that sentence is prose the seed holds generic, so it is read as "
        "present-or-absent and only a lost one is drift. Latched by its writer to one "
        "row a day.",
        fields=("docs", "keys"),
        subject="instance"),
    "wizard_build_degraded": Event(
        "A new-routine build's stage generation failed hard and the routine was scaffolded "
        "from the verbatim pattern (`authoring/scaffold`). run_id empty: a build happens in "
        "the daemon; detail carries the cause."),

    # ---- what the operator's surfaces are owed ----------------------------------------------
    "answer_undelivered": Event(
        "An operator's ANSWER that no run will ever read has waited past "
        "`daemon/watches/owed.UNDELIVERED_DAYS`: its conversation finished during the turn it was "
        "filed in, or its routine is off, retired or has no clock. One row per routine or "
        "conversation per day; `answers` how many, detail naming each question id.",
        fields=("answers",),
        blocked="you answered a decision and NO run will ever read the answer — "
                "deliver it or settle it on the Decisions page "
                "(scheduling/answer_pickup)",
        standing=True),
    "hook_stream_diverged": Event(
        "The two readings of which one-shot fires next disagree: the request spool, which the "
        "daemon FIRES from, against the hook stream's fold, which the console SERVES "
        "(`readmodels/one_shots`). `only_in_spool` counts armed requests the fold cannot "
        "see, `only_in_stream` pending rows the spool no longer holds; detail names each as "
        "`<slug>/<request id>`. routine and run_id empty. What fires is unaffected. Cooled "
        "down because the check runs on a polled surface.",
        fields=("only_in_spool", "only_in_stream"),
        cooldown_h=12,
        subject="instance"),
}

#: The events that mean WORK THAT WAS DUE DID NOT HAPPEN, each with the line the console labels
#: its row with — the ones nothing else surfaces, because what did not happen leaves no run.
BLOCKED_EVENTS: dict[str, str] = {
    name: event.blocked for name, event in EVENTS.items() if event.blocked}

#: The blocked events whose writers latch while a condition holds. What makes an event standing
#: is that latch, not how bad it sounds: one filed per failure episode or once per process
#: counts occurrences, and stays an incident.
STANDING_EVENTS: frozenset[str] = frozenset(
    name for name, event in EVENTS.items() if event.standing)

#: event → hours one filing keeps the next quiet for the same routine: readings of a condition
#: that is simply true for a while, taken at a moment that repeats (a run end is reached once
#: per resume, a polled surface once per page load) and latched by nothing else.
REPEAT_COOLDOWN_HOURS: dict[str, float] = {
    name: event.cooldown_h for name, event in EVENTS.items() if event.cooldown_h is not None}

#: Partial finishes, split by whether a budget forced them. Read per routine, never fleet-wide.
ENDING_EVENTS = ("budget_exhausted", "run_partial")


def subject_kind(event: str) -> str:
    """What the event's `routine` field names (`SUBJECT_KINDS`)."""
    return EVENTS[event].subject


def kind(event: str) -> str:
    """`STANDING` for a condition filed while it holds, else `INCIDENT` — also for a name this
    table does not carry, since a count measures facts where a span would measure uptime.
    """
    return STANDING if event in STANDING_EVENTS else INCIDENT
