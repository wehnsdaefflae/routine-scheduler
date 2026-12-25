# Architecture reference

How routine-scheduler is put together, subsystem by subsystem. This is the DETAIL tier:
`CLAUDE.md` carries the working conventions, the commands and the core contracts an agent
needs before touching anything; everything below is here to be looked up when the work
actually reaches a subsystem.

Deeper single-topic guides live beside this one: getting started, examples, child runs,
background tasks, triggers, schedule-once, run gates, lanes & tags, conversations,
playbooks, rules & permissions, curated rules, rule assists, reminders, items, messages,
status pages, sandboxing, admin, OAuth connections, remote machines, browser sessions,
darknet, usenet, notifications, search, run analytics, output compression, revise recipe,
the model gateway, prompt anatomy, endpoints, authoring — and `designs.md`, which is
the only one that describes work NOT built.

## Packages

`src/rsched/` is 32 packages in one fixed order. A package imports only from the packages listed
before it; `tests/test_layers.py` holds the order and fails on a new import that points upward
(the ones that still do are listed in `tests/layers_known.json`, which only shrinks).

| package | holds |
|---|---|
| `core` | paths and atomic file IO, ids, stamps, memoization, processes, spools, schema guard |
| `health` | the health stream: its vocabulary, its one writer, its one parser, its folds |
| `hooks` | the hook record and its vocabularies, the instance-wide stream, the mirror rows |
| `git` | every git call, commits under a lock, stale-lock removal |
| `secrets` | the central and per-routine credential stores |
| `connections` | OAuth providers, token store, scopes |
| `config` | `ServerConfig`, `RoutineConfig`, model roles, schedules, the config loaders and `config.yaml`'s writer |
| `fleet` | lanes, standing jobs, shared stores, slug incarnations |
| `endpoints` | model transports, the route catalog, limits, prices, failover |
| `redaction` | credential needles and the screens that keep them out of records |
| `utils` | the global util library: header contract, catalog, verbs, call-tree needs |
| `permissions` | capabilities, grants, the grant policy, read depth |
| `sandbox` | the Landlock jail, sealed paths, toolchain roots, the micro-VM |
| `execution` | the one jailed-process seam and its environment, `shell`, routine scripts, util staging |
| `machines` | remote machines: access, mounts, privilege, the compute queue |
| `library` | rules, permissions docs, patterns, playbooks, workflow patterns, seeds |
| `reminders` | reminder stores, matching, tallies |
| `items` | the maintenance-item index |
| `messages` | inbox, questions and answers, reports, proposals, proofs |
| `runs` | a run on disk: transcript, index, ledger, usage, retention, conversations |
| `scheduling` | fire times, triggers, one-shots, the global pause, run gates |
| `measures` | run overhead, frictions, run health, change evaluation |
| `setup` | the setup surface and its remedies |
| `settings` | the settings EDIT flow: fields, the judge, drafts, patch models and merge, `config_patch` checks |
| `lint` | the checks behind `rsched lint` and `validate` |
| `authoring` | what the system model writes: a routine from a pattern (recipe, description, scaffold), a new pattern, a playbook from a conversation |
| `playground` | the opt-in experimental retrieval layer of a flagged conversation |
| `engine` | the run loop, prompt, actions, observations, asks, children, finish, memory |
| `readmodels` | console-facing folds over the stores |
| `daemon` | the scheduler process: runner, reaping, watches, restart |
| `web` | the HTTP API and console host, routers by area |
| `cli` | the `rsched` command line |

The console under `static/` has its own folders. `index.html`, `app.js` (the shell and route table),
`sw.js`, the manifest and the icons stay at the root; a page's entry module is `page.js`. Only
`app.js` and the page itself import from a page's folder (`tests/test_static_folders.py`).

| Folder | Holds |
|---|---|
| `lib` | DOM, formatting, markdown and routing helpers |
| `data` | the API client, live streams, tracing, push, and the stores several pages read |
| `components/<concern>` | widgets more than one page uses, or the shell itself |
| `views/<page>` | one page and the parts only it uses; `views/routine/settings` is the routine page's Settings tab |
| `styles` | every stylesheet |
| `a2ui`, `fonts` | the A2UI renderer; the self-hosted faces |

## How a run works (engine/)

The turn loop (`engine/loop/loop.py`) is the heart — `EngineLoop.run` spells the turn order out in
one place, each step's body a method named for it; `engine/loop/runtime.py` is the entry above it
(`run_routine`, workflow loading/decomposition) and `engine/loop/runend.py` what a finished run
leaves on the books (its measures, the usage row, the cache-health and cost-trend events),
`engine/loop/construct.py` the loop's state at construction, `engine/loop/boot.py` the initial
message list (kickoff or resume rehydration — the once-only guards included, in the scope
`engine/loop/guardscope.py` defines), `engine/models/completion.py` the get-one-valid-action side (the
schema retries; `models/serving.py` which model answers the turn, `models/judge.py` the checks its
reply must pass, `models/degrade.py` what recovers a turn that brought none, `models/fallback.py`
the step down the chain), with `engine/loop/wrongturn.py` the MEASUREMENT beside it — a turn that comes back
well-formed and WRONG files `wrong_turn_detected` (every net in `engine/models/degrade.py` answers a
turn that failed to ARRIVE; a wrong one is, to that ladder, a success), changing no effort, no
model and no retry: R2652's first increment is the trigger alone, so the rate can justify the
ladder rather than the other way round. `engine/actions/rejectionmemo.py` is what that rate then bought
(F736): it remembers the rejection MESSAGES this run has already earned, so a repeat earns a
correction naming the field in the contract's own words plus the turn that first earned it, and
that retry sheds the provider grammar instead of re-sending the identical ask — within the same
three attempts, and never by ending the run, which the measured specimens show would cost more
than the retries it saves. Its `answer_refusal` is the sibling for the other half (F762): a
CAPABILITY refusal is deterministic and permanent for the whole run — only the user switches a
capability on — yet the refusal is corrected inside the retry cycle and dropped as debris with
it, so the next turn's prompt held no trace and `vodafone-outage-claims:20261023-024513`
re-emitted a write to its own `main.md` at turns 17, 18, 19 and 34. The first such refusal now
posts one ENGINE NOTE (permanence + the gate's text), and a later identical attempt is answered
as a REPEAT naming the turn it was first refused at. The verdict is re-asked of the LIVE policy
every time and never replayed from the memo, so an `allow once` folded in mid-run makes the next
attempt legal; a refusal that could legitimately succeed later (a schema rejection, a file not
written yet) is not this module's business at all. `engine/loop/control.py` holds
the signals a live run obeys (abort, pause gate, the per-call cancel), `engine/loop/feeds.py` the
between-turn feeds (injection drain, slash commands, child announcements) and
`engine/loop/switches.py` the `control.json` switches (model, deliberation, rule bindings, a live
config change), `engine/finish/verdicts.py` and `engine/finish/closeout.py` how a run ENDS (the
engine-authored verdicts, and the one close-out every ending shares — result.md, autocommit,
health event, final status) with
`engine/finish/finishstands.py` the one line between the loop and `engine/finish/gate.py`'s guards —
a gate that RAISES files `finish_gate_failed` and the run finishes on its own authored summary,
because that summary is the only part of a run that survives it (F658), `engine/observations/floor.py`
the renderer's two floors — an error result every action kind words, and a renderer that RAISES
files `observation_render_failed` while the run reads the raw result instead of ending (a resume
re-renders every stored observation, so a raise there was a run no resume could recover), and
`engine/asks/protocol.py` the ASK protocol (`ask_user` and the grant-gated approvals, and the ask-back
that can answer any of them) with `settings/config_bridge.py` the filing check of the
`config_patch` an ask may carry, `engine/asks/batch.py` the fan-out that files SEVERAL questions
from one action through that same seam, `messages/askclass.py` the rule deciding each record's
class, `engine/asks/grammar.py` the action's grammar, `engine/asks/replies.py` which reply settles which
decision, `engine/asks/dialog.py` the records an ask-back left open and
`engine/asks/closing.py` the class's reader — which of a run's own
asks ride its finish,
`engine/actions/outbound.py` the two handlers that answer about the instance rather than to the
user (`schedule_run`, `report`) beside their renderers `observations/routines.py` and `observations/reports.py`,
`engine/finish/donothing.py` the `do_nothing` action (D186) — a run's first-class statement that
nothing was due and why, whose `grounds_a_finish` predicate is also the one both the live loop
and `boot`'s resume rebuild ask before counting an observation towards the fabrication guard, and `engine/models/overflow.py` the
provider-overflow vocabulary and the two request-fault nets (`shrink_window`,
`shrink_prompt`) that sit under the compaction gate in `engine/prompt/window.py`. Each turn:
check budgets → pause gate → drain injected user messages (`inbox.py`) → announce finished subruns →
get ONE valid action from the model (3 attempts: up to 2 schema-retries) → dispatch → append the observation →
repeat until `finish`. A `finish` emitted while an undrained user message waits (the message landed
AFTER this turn's drain — the finish-window race, R108) is deferred, not executed: the loop rejects
it as an observation and delivers the message as the next turn, so no instruction needs a manual
"resume" to be seen; only the spent reserved-finish turn ends anyway, its summary naming the
still-queued message (delivered by the next leg's boot drain). **Budgets are one unified primitive** (`engine/budgets/ledger.py`: a `Budget` = a stop
condition over a resource, a `BudgetLedger` over them, `allocate()` for child slices) shared by the run,
a conversation reply window, a subtask, and a subrun — `RunContext` holds the live meter, the ledger holds
the limits (single-writer status.json preserved).
- **One action per turn** is enforced: the model returns a single JSON object matching `ACTION_SCHEMA`;
  `normalize_action` + `validate_action` (`engine/actions/validate.py`) repair grammar debris from weak/constrained
  models — and, through `engine/actions/fieldshapes.py`, the lossless evidently-intended shapes (a numeric
  string for an integer, one id for an id list, `X.md` for memory note `X`, one reminder label in a
  list) — and return precise per-kind errors. `validate.py` is the single source of truth for what a turn
  may do — adapters, UI, and the CLI event renderer all key off it; the kind names themselves, and the
  per-kind tables the layers below the engine read, are `core/actionkinds.py`. A workflow's `tools:` allowlist AND
  the routine's **capabilities** (`permissions/capabilities.py`) are enforced there too: allowed kinds = workflow tools
  ∩ (base ∪ enabled capabilities), plus path gates (runs/ needs the previous-runs depth; a run NEVER
  writes its own recipe — main.md / stages/ / **tuning.yaml** — unlocked only by the
  **`write_recipe`** capability (the `recipe-authoring` permission; the model emits an ordinary
  write_file / edit_file and the engine decides from the PATH, `grantpolicy.is_recipe_path`) OR a
  per-leg **revise marker** (`runs/revise.py`: the run-view "revise recipe" mode drops one, the
  loop reads it ONCE and grants recipe self-write + the file-edit kinds for that leg only; an
  approved recipe-revision card drops one marked `leg: "edit"`, whose leg is NARROW —
  `engine/finish/reviseleg.py`). A
  filesystem write root over the routine's own dir does NOT unlock it: that was the pre-0.261.0
  shape, where granting a routine write access to its working directory silently handed it the
  right to rewrite its own instructions.
  `routine.yaml` is NEVER writable by any run, even under an fs_write_root or a revise — config is the user's,
  no exceptions (the block is by FILENAME anywhere the run can write, external repos included — a
  deliberate over-block: any file named routine.yaml is treated as config); the machine-tunable knobs live in tuning.yaml, where the FILE boundary is the
  permission boundary; `rundepth.read_gate` backstops absolute paths and scopes `runs: last`,
  and since D207 the SAME depth is compiled into the Landlock jail — `rundepth` is the one
  predicate, `ownseal.mount_own_dir` mounts only the permitted run dirs, so a util handed an
  older run's absolute path is refused by the kernel and not merely by the action layer).
  A disallowed/switched-off call is corrected inside the schema-retry cycle with an error naming the
  covering permission, and never becomes a turn.
- **The system prompt is composed once at boot** (`engine/prompt/composer.py`; the harness contract in
  `harness.py`, the CAPABILITIES section in `capabilities.py`, the state digest in `digest.py`, observation rendering in `engine/observations/render.py`):
  harness contract → action schema
  + example → workflow body (the routine's own `main.md`, with its `## Done when` — the general rules it
  holds are named in the state digest, their prose NEVER inlined; a SUBRUN inserts its INSTRUCTION brief
  here, a top-level routine does NOT — its task is baked into the recipe) → **capabilities** (model +
  context window, the action kinds usable this run, enabled capabilities + held permissions' short
  conduct notes,
  spawnable workflow patterns, the util catalog at name+summary altitude — ONE util's usage on demand via
  `util name=list args=["<name>"]`) → **state digest** (phase, `state/` and `artifacts/` — each capped at
  `digest.DIR_LIST_MAX` entries, newest first — stage modules, held rules, last result,
  the LEDGER's earlier entries, open/answered questions, inbox messages). Effect actions (`util`/`read_file`/`write_file`/
  `edit_file`/`read_file`) run through `engine/actions/executor.py`, the effect table — a `util`, `script` or
  `shell` call is `utilcall.py`, `scriptcall.py` or `shellcall.py`, and `callend.py` names how one ended when it
  did not simply exit; a `write_file`/`edit_file` may carry
  `then_script` — one of the routine's scripts, run the moment the change lands, both results in
  ONE observation (`engine/actions/thenscript.py`, SoL-Pi's Action Fusion: 1,089 of 3,459 writes in 160
  fleet runs were followed straight by a run of the file just changed, each a whole turn). The
  riding script is validated, HELD and secret-gated as the `script` action it would be alone, is
  skipped when the change did not land, and is shown in the schema only where `script` is a
  usable kind. Everything else is reachable on demand (read_file
  stages/history, read_rule, util name=list, memory_read).

  **What that costs, measured 2026-09-11 across all 33 live routines:** the composed prefix averages
  **27.7k tokens**, re-read on every turn — CAPABILITIES 32% (util catalog 4.0k, permission notes 3.1k),
  state digest 21%, harness 21%, action schema 16%, recipe 10% — which is roughly a quarter of the
  instance's weighted spend. It is nearly all load-bearing: **61.7% of util calls** since 2026-09-01 were
  made COLD, straight from the catalog with no `list`/`search` first, reaching 63 of the library's 134
  utils, while `search` was used 10 times against 370 `list` calls. So the catalog is not a convenience
  over a discovery mechanism — it IS the discovery mechanism, and `list` serves the exact-usage half it
  was designed for. Re-run the decomposition with `~/.config/routine-scheduler/prefix-probe.py` rather
  than re-deriving it.
- **The message list is a prompt-caching contract**: composed once, appended-to only, never mutated —
  so providers serve each turn's prefix from cache (~0.1x). Per-turn boilerplate is banned: the util
  reminder is ONE-SHOT on the kickoff/resume note, the history pointer re-appears only every 10th turn,
  and a turn's retry debris — schema-retry pairs, a refused finish and its re-drive note, a failover
  notice — is dropped from the live prompt once the turn's action is accepted (the transcript keeps
  the error events). A failover's DURABLE half is a separate, appended ENGINE NOTE and is not debris:
  a substitute with a SMALLER context window falsifies the CAPABILITIES line composed at boot, which
  the run plans every read against (`engine/models/substitution.py`, F539). The debris is remembered by
  identity, not as the tail past a length
  (`engine/loop/turndebris.py`): a model switch mid-turn re-fits the prompt to the new window, and a
  compaction there moves it. Cache traffic reports as usage `cached_in`/`cache_write` (kept OUT of `in`, so
  token budgets keep their meaning). A provider's cache is earned by a BYTE-STABLE prefix and by
  nothing else — there is no per-run key an adapter is handed. FOUR sanctioned exceptions
  rewrite the list in place:
  compaction (below — the window clamp included), schema-retry debris cleanup, the media fallback
  (a failed image turn's tail message is rewritten text-only), and a rule unbind the user asked to
  ERASE (`switches.apply_rule_drop`: the messages carrying the rule's text become a tombstone, opt-in
  because the cache breaks from the first edited message) — each invalidates the provider cache
  once, by design.
- **Compaction archives context to a navigable on-disk history** (`compaction.archive_middle`): when
  the prompt exceeds ~60% of the resolved model's `context_tokens` — ~80% once cache hits are observed
  (compaction rewrites the prefix and invalidates the cache, so carried context is cheaper than
  re-archiving) — the middle turns are elided by the deterministic one-line digest
  (`compaction.maybe_compact`) and that same middle is reorganized into markdown files (~≤100 lines
  each) under `runs/<ts>/history/` + `INDEX.md`. ONE fit test (`compaction.archival_fits`, which reserves the
  archival prompt, the history schema and the model's own output) decides every candidate in
  order — the configured compaction model, then the routine's `tool_call` model (machine work
  belongs on the cheaper tier), then the main model — and when none fits the archival is SKIPPED
  with `archival: "skipped"` plus `archival_skipped` on the compaction event rather than posted
  to a model that will 400. Its spend is folded into the run's usage. The digest is what the prompt carries meanwhile, and what it keeps if the archival
  fails. The on-disk transcript keeps everything regardless.
- **The archive is built OFF the hot path** (`engine/loop/archival.py`). The archival call takes
  180-600s and it used to take them from the run, mid-work. The two tiers are now split in
  TIME rather than traded off: the deterministic digest lands instantly and the run carries
  straight on, the archival runs in a daemon thread against the middle that was just elided,
  and when it finishes the run is told — by an APPENDED note, never a swap, because rewriting
  the digest would be a second rewrite of the prefix and a second cache invalidation for one
  compaction. **The guardrail this is built around**: the mainstream instant compaction is
  instant BECAUSE it is summarize-and-replace, which is lossy. Nothing here summarizes anything
  away — the transcript keeps every byte, the archive is still built losslessly from the real
  middle, and the digest is a PLACEHOLDER in the prompt for the minute the archive takes. What
  changed is when the run gets to keep working, not what it ends up with. A run that FINISHES
  inside the archival window settles it (`archival.settle`, a few seconds — the run's work is
  over, so nothing is waiting on the model, but a conversation's reply is rendered from the
  finish so it stays short); one that would need longer is abandoned with the reason recorded,
  which is exactly the degraded fallback the synchronous path already had.
- **The archive INDEX is engine-owned** (`compaction._build_index`). The model supplies each
  file's CONTENT and a one-line `about`; the engine supplies the filenames (`t<turn>-<slug>.md`)
  and therefore writes `INDEX.md` — the same split that has always governed `.memory/INDEX.md`,
  and for the same reason. It used to hand back a free-text index it had written against its OWN
  names, which `_swap_in_history` then renamed: the index was a map to files that did not exist.
  Measured on the live instance before the fix — one archive cited 102 filenames of which ZERO
  resolved, 36% of all history reads returned ENOENT, and runs paid a stereotyped three-turn
  recovery (read INDEX, read the bare names and fail, read the prefixed names) over and over.
  Two archives had an `INDEX.md` whose entire content was the string `INDEX.md`. The invariant
  now is that every file in the archive has exactly one index line under the name it was written
  with; entries from earlier passes are carried forward by the ENGINE (the model used to be
  asked to keep them and silently dropped them — one archive listed 13 of its 23 files) and the
  prior index is no longer re-fed to the model, which had grown the archival prompt to 20 KB by
  a run's 23rd pass.
- **One turn to externalize before the middle goes** (`window._warn_before_eviction`). Retention
  is POSITIONAL — head 6, tail 24 — so a load-bearing fact in the middle survives only in
  `history/`, reachable if the run remembers to look. `note` and `memory_write` already exist to
  carry a fact out of the conversation (LEDGER.md is the engine's, written from the finish); what was missing was the moment to use
  them. The archive is deferred by exactly one turn and the run is told why — and the deferred
  pass is OWED (`loop._evict_owed`): the next turn takes it under the cap that decided it, so
  "the archive happens on your next turn" holds even when the cap has moved since. It did not
  before: a stage boundary's decision lasts one turn, so re-testing the ordinary gate spent the
  once-per-run warning on a pass that never came, and the compaction that did come later came
  unannounced. The owed pass carries the boundary's stage and economics with it too. Safe by
  construction: when the FRACTION binds the gate there is 20-40% of the window before the hard
  ceiling, a whole turn of slack; when the CEILING binds there is none, so the warning is
  skipped and the archive happens now. `clamp_to_cap` runs unconditionally afterwards either
  way, so a deferred turn cannot 400. Once per run — per reply, in a conversation — and a
  resumed leg, whose replayed window is evicted again, reads the warning back from its
  `evict_warning` mark rather than giving it twice (`engine/loop/guardscope.py`).
- **History recall** (`engine/memory/recall.py`): the archive is one more store the relevance-trigger
  layer surfaces from. When what the run just did overlaps an archived topic, the observation
  tail names ONE file and the turn it was archived at — a pointer, never a fetch, and free
  (it rides a message the run was getting anyway). It is not a rule ASSIST because an assist's
  payload is a static line and this one is computed. Measured over four real archived runs:
  at least one useful file in the top 3 for 23% of the moments a run actually went looking,
  37% in the top 5 — but split by archive size that average hides the result, since archives up
  to ~23 files hit the top 3 for 7 of 8 moments while a 101-file archive managed 1 of 22.
  Deterministic overlap works while the archive is small and degrades as it grows, so it
  surfaces one file above a floor score rather than a list, and the semantic path (embeddings)
  waits behind evidence that the cheap one is insufficient.
- **Past-run search** (`engine/memory/runsearch.py`) asks the same question ACROSS runs: `memory_read`
  given `args` (words) instead of a `name` searches the routine's earlier transcripts — what
  each run saw and said, a person's messages, each finish summary — through a SQLite FTS5 index
  in `runs/.recall.sqlite` (engine-owned, gitignored with `runs/`, refreshed at each search; the
  searching run is excluded). BM25-ranked, up to three hits from different runs, the best with
  its neighbouring records, the rest one snippet each: a bounded observation rather than a cold
  transcript read. No model call and no dependency beyond the standard library — Hermes Agent's
  `session_search` is the model, and its own docs had dropped the LLM summary it once added.
- **The REVIEW LEG** (`engine/finish/reviewleg.py`): Hermes Agent's learning
  loop — after a turn it forks the agent onto the SAME cached prefix with a review prompt and a
  narrow tool allowlist, and lets the fork write memory — fitted to a scheduled run. It runs in
  the close-out every ending shares (`closeout.finish_run`), after the run's authored finish and
  before the finish event, the ledger entry and the autocommit, on the same message list and
  the same schema (the allowlist is enforced at validation; changing the schema would break the
  cached prefix). It runs only when the run's OWN RECORD gave it a reason — actions that failed,
  a hold, refused replies, a repeat or cycle warning, a person writing in, a `partial` or
  authored `failed` ending, notes unread for 20 runs — never on a counter (Hermes switches its
  own review off for cron at ~30K tokens an event), and not when the run kept a note itself, was
  aborted, spent a budget, or is a child, a conversation, a detached task, a narrow revise leg
  or an admin leg. It holds `memory_read`/`memory_write`/`read_file`/`finish` for at most 6
  turns and 5 minutes; an existing note is revised only after the leg read it, and deleted only
  to fold it into another note the leg wrote. Its events carry `review_leg` and are left out of
  the task's overhead; a `RECIPE REVISION:` line it names joins the run's one D200 card; a leg
  that fails for any reason costs the run nothing but the leg. `ServerConfig.review_leg`
  (config.yaml, on by default) is the instance's switch. Which notes the runs actually read is
  counted per note in `.memory/.reads.json` (`engine/memory/notereads.py`), engine-owned beside
  `INDEX.md`; nothing deletes a note for being unread — the leg is told and may fold it.
- **The gate is sized in CALIBRATED tokens.** `estimate_input_tokens` is 3.5 UTF-8 bytes per
  token — a packing guess, not a tokenizer — while every gate compares it against a real window.
  So `window.note_prompt_size` divides what the provider just REPORTED by what was estimated,
  subtracts the action schema the provider counted and the message list does not carry, ignores
  any turn whose estimate is under a fifth of the window (the framing overhead is roughly fixed,
  so the ratio explodes on a short prompt), and clamps to 2x. `window._calibrated_window` then
  restates the window in those units and `compact_if_needed` passes it to every gate below
  through that one line. The ratio is run-local rather than per-model: what it mostly measures is
  how this CONTENT packs. Before it the estimate was corrected only BY a provider's oversize
  400 — the overflow nets in `engine/models/overflow.py`, which remain the backstop.
- **…and the same prompt is measured BY SEGMENT** (D270, `engine/prompt/segments.py`): on the
  same turn and by the same writer (`note_prompt_size`), the prompt's make-up is recorded in
  those calibrated tokens — the composer's own `(name, text)` sections (harness, schema,
  example, workflow, instruction, capabilities, digest, messages, reports) plus the two
  segments the message list grows, `history` (what the model said) and `observations` (what the
  engine handed back). It is the composer's segmentation and not a second one, so the breakdown
  cannot disagree with what `join_sections` actually sends. Written to status.json as
  `prompt_segments`, served by `GET /api/runs/<id>` and drawn as the run rail's stacked `prompt`
  bar (`static/views/run/prompt-segbar.js`, lazily added so a run measured before D270 gains no
  caption); the Stats half of the order is not built. **A click on a segment opens its TEXT**
  (R3341, `readmodels/run_view/segment_text.py` behind `GET /api/runs/<id>/prompt-segment`), and the
  answer says which of three things it is holding: the two GROWN segments are REPLAYED from the
  transcript through the engine's own renderers, an always-on section is the leg's COMPOSED text
  captured once at boot (`engine/prompt/capture.py`, on the operator's authorization — the prompt
  text is persisted nowhere else, and re-composing a section at read time would drain a shared
  store and write transcript events on every tap), and a run booted before that capture existed
  says its text was never stored. **Still diagnostic only — none of it enters the
  prompt**,
  because the composed prompt is a caching contract and a mutated byte invalidates the
  provider's cache for the rest of the run (`tests/test_prompt_segments.py` holds the
  measurement to byte identity on both the joined system prompt and the message list).
- **`maybe_compact` takes the cap as an ARGUMENT** (`compaction.maybe_compact(messages,
  turn_records, cap_tokens)`): the caller's decision is the only one. A second gate inside it
  re-testing its own fraction meant every pass triggered below that fraction spent the
  eviction-warning turn and then archived nothing.
- **Stage-boundary compaction** (`engine/context/boundary.py`): the gate above is a SIZE check, and on a
  1M-token window it almost never trips — 14 passes in 160 fleet runs (2026-09-17..10-08), while
  the median request carried 148k tokens and re-read all of it every turn at the cache price. So
  at a STAGE BOUNDARY — the run reaching a stage it had not reached, by reading its
  `stages/<name>.md` (`ctx.phase` moving) OR by recording it in `state/phase.json` (the visited
  set growing; a run that routes by its cursor alone never moves `ctx.phase`, F563) — the gate
  asks whether archiving the middle NOW costs less than carrying it to the end of the run. That is
  NVIDIA SoL-Pi's Online Context Compact test, priced in uncached-input-token units at
  Anthropic's list ratios: the per-turn saving (`before − after`, at the cache-read price once
  the provider has shown cache hits) against the one-time cost (the kept prefix written once
  more, plus the archival call reading the middle and writing ~5% of it back). The HORIZON is
  turns per stage reached so far × stages still ahead, capped by the turn budget; the pass is
  taken when the run has `boundary.MARGIN` (2) times the breakeven ahead of it — replayed over
  525 real boundaries, 2 kept 98% of the first passes' net saving with a third fewer passes. A
  boundary pass is taken WHATEVER the size gate says (its cap becomes 0), so unlike the 0.85
  discount it replaced it does cause passes the size gate would never have made; that is the
  point. Every anti-thrash guard still applies (the incompressible head+tail floor, a middle
  under 8 messages, less than 5,000 estimated tokens of growth since the last pass), the
  first look a run or a resumed leg takes is never a boundary, and a boundary that finds the
  previous pass's archive still in flight lets its pass go — one archive runs at a time and a
  second is dropped, so the pass would elide a middle that never reaches `history/`. The pass is stamped
  `anticipated: <stage>` and `economics: {saving_tokens, cost, per_turn, breakeven_turns,
  horizon_turns, compact}` in its `compaction` transcript event, so a boundary pass is
  distinguishable from a forced one and the constants can be tuned from what the test did.
- **Phase is derived, never bookkept**: the stage modules ARE the phases — `library/stages.py` builds the
  UI's phase-graph diagram from the routine's own `stages/*.md`,
  in the order main.md STATES — its numbered `## Run flow` list or its arrow chain
  (`stages.declared_order`; a stage named in neither follows by first mention, so every routine
  still has a diagram) — and
  the engine tracks the run's live position from its stage-module READS: a `read_file` of
  `stages/<name>.md` stamps `ctx.phase` (executor) → status.json (every turn) → the run tail's `state`
  event, which also fires on phase change (`/phasegraph` endpoints,
  `static/components/rail/phase-graph.js` — rendered in the run view's rail and the conversation artifact
  rail, current phase highlighted live). Each node is a LINK into the transcript at the turn the
  phase begins (`phase_stats.first_turn`), as each sub-run row links to the parent turn that
  started the child (`subruntree.start_turn`) — one mechanism, `components/transcript/turn-link.js`: a turn box
  carries `data-turn`, the address is `#/run/<id>?turn=N`, and landing opens the folds on the way
  and flashes the box (`static/lib/landing.js`). The transcript renderer chapters the say stream with
  labeled phase dividers from the same per-event `phase` stamp, so a run reads as a story. `state/phase.json` stays recipe-private state (the digest
  shows it); it does NOT drive the diagram. Every `assistant_action` transcript event is stamped
  with the ACTIVE phase, so the rail is also an instrument panel: `run_view/phases.phase_stats` (served at
  `/api/runs/<id>/phases`) derives per-phase turns / tokens / cost / wall-clock from the
  transcript — dispatch time lands on the acting phase, completion time on the phase that produced
  the next action; a stage the run jumped over (zero recorded turns) renders as `skipped`, never a
  positional ✓. The sibling read-model
  `fileactivity.py` (`/api/runs/<id>/files` → `components/rail/file-activity.js`) derives per-file
  read/write/edit counts from the same transcript's OBSERVATION events — so subruns and user slash
  commands count — feeding the rail's files card on the run view and the conversation.
- **Consequence reminders hold an action BEFORE it runs** (`rsched/reminders/` +
  `engine/reminders/layer.py`, gated by the `reminders` capability). A run leaves itself a
  `(regex → consequence)` reminder on the same turn it notices an action had an unintended effect
  (`remind`, a no-turn side field like `note`); thereafter an action whose canonical string
  (`canon.canon`) matches is HELD — not executed — and the caution is put in front of the
  model, which decides again. Two stores by blast radius: the routine's own `state/reminders.json`
  (autonomous) and the library's `reminders/` (approval-gated; the union is deduped by regex with
  local winning). Every fire is tallied and labelled four ways (`remind_feedback`:
  could_not / would_have / did / didnt), which is what makes a pattern tunable and the layer
  measurable. One hold per REMINDER per run (per reply, in a conversation; kept across a
  resume — see below): once the caution is in the run's context, a differently-worded action
  it also matches runs unheld, and re-emitting the held action is the confirmation to proceed —
  the same anti-livelock shape the claim verifier uses. A curated
  reminder declares its reach (`universal`, or `listed` for the routines whose settings list it);
  rules-review curates the store from a census of every routine's own — and at `reminders:
  global` it may RETIRE a row in another routine's store (`remind {op: dead, target}`, D231,
  `rsched/reminders/dead.py`): the row keeps its whole tally, which is the evidence that the pattern
  was too broad, and stops firing, annotated with who/when/why. That exists because an addressed
  report is read on the owner's next scheduled run and a routine whose config is `enabled: false`
  has none. This layer's patterns, a stage's declared exit checks
  (`engine/finish/exitchecks.py`) and the rule assists (`readmodels/gatereplay_assists.py`) can be
  REPLAYED OFFLINE over archived transcripts —
  `readmodels/gatereplay.py`, pure (parsed event rows in, a report out, no model call) behind
  `rsched gate-replay` (`cli/gate_replay.py`), the only half that reads a run directory. That is
  the regression suite for a harness change: a candidate regex is measured against the runs that
  already happened — how many turns it fires on, how many it would HOLD — before any run pays
  for it, and the split exists because no test may read the live homes
  (`tests/production_guard`). Full narration in [reminders](reminders.md).
- **A candidate RULE TEXT is replayed over past decision points before it reaches its holders**
  (`engine/loop/rulereplay.py`, pure, behind `rsched rule-replay` — `cli/rule_replay.py`, the only
  half that reads a run directory or calls a model). A rule revision reaches every routine
  holding it at once, and is otherwise judged only afterwards. The archive answers instead: a
  stored transcript replays into the exact message list the model read
  (`engine/history.replay_messages`), the candidate text is swapped into the observations of the
  run's own `read_rule` — the ONLY place rule prose reaches a run, since `composer` inlines none
  of it — and one model call per point asks the decision again. Two arms, reported apart:
  HELD-IN points are turns where the targeted failure happened and the action should change,
  HELD-OUT points are ok decisions the revision should leave alone. The result rides
  rules-review's `rule_confirm` request, so the operator approves with evidence. Its limits are
  stated in the report rather than in a caveat: single-step, the world has moved on since the
  trace (which the optional baseline arm measures by re-deciding each point with the CURRENT
  text), the comparison is `canon.canon` and so under-reports change, and `runs/` keeps
  30 runs per routine. Same pure/thin split, for the same reason — plus a second one here: the
  model call is an injected callable, so the logic is tested without model access.
- **A curated rule surfaces itself at the moment it applies** (`rsched/library/assists.py` +
  `engine/assists/assist.py`, `engine/assists/predicates.py`). A rule declares `assists:` in its own
  frontmatter — a deterministic predicate over the SITUATION plus the operative line to surface
  when it fires. SEVEN moments (`assists.MOMENTS`): a pre-action HOLD, an observation tail, a
  turn-boundary ENGINE NOTE, a spawn and a child-exit ENGINE NOTE at the two ends of a child
  run's life (those four free), a finish-gate deferral (one turn, because a line surfaced as a
  run ends is one nobody can act on), and `run-end` — a line in `state/notes.md` addressed to
  the NEXT run, which is why its payload is `note` rather than `remind`: the run is over. The moment and the payload are coupled
  (`assists.MOMENT_PAYLOADS`): `pre-action` can only hold — the only way to reach a chosen action
  is to stop it — and the free moments cannot hold, having no action in hand. A `pre-action` hold
  goes through the same seam the consequence reminders use (`engine/loop/hold.py`). The curated half of the same relevance-trigger layer the consequence reminders are
  the self-authored half of. Compliance-CHECKING most rules is impossible — a compliant and a
  violating run leave byte-identical traces differing only in reasoning — but relevance is a
  property of the situation, which IS in the trace: the rule you cannot check, you can time.
  One fire per assist per run (per reply, in a conversation); a predicate that raises is inert.
  Full narration in [rule assists](rule-assists.md).
- **Every moment a hook can fire at is named in ONE table** (`rsched/engine/assists/points.py`, which
  also evaluates it). The operator asked on 2026-10-26 whether hooks are fully
  implemented, naming "a pre-action hook, post action hook, pre finalize hook, and many more".
  Three of those already fired — each at a hard-coded call site, with nothing naming the set, so
  the question could only be answered by reading the turn loop. `POINTS` is that set: per point
  what it can reach, which payloads it may carry (`remind` / `note` / `hold` / `action`), its CARRIER (an
  observation tail, an engine note, a held turn, a prompt section), which mechanisms fire there
  today and the engine seam that does it. The rule layer's five moments and the reminder layer's
  eight trigger kinds both MAP onto it (`for_moment`, `for_trigger`, pinned against
  `assists.MOMENT_PAYLOADS` and `reminders.store.KINDS` in `tests/test_hooks_points.py`), so the
  registry is one vocabulary rather than a second opinion beside them. Every point names who
  fires there and from which seam; neither may be left out of a row. The two RUN-TREE ones go
  through the rule layer where the
  engine delivers a child's row to its parent (`child-exit` on its hand-back, `spawn` on its
  start). `run-end` was the first point whose carrier is `prompt_section`: it reaches the NEXT
  run rather than this one, through `state/notes.md`, whose tail the next state digest renders —
  the channel that already existed, rather than a new store needing a new reader in the prompt.
  It fires in `engine/finish/closeout.finish_run` after `result.md` and before the autocommit, so the
  line is committed with the run that learned it. `restart` shares that carrier and is the only
  point fired from OUTSIDE a run (`engine/assists/restart_hook.py`, called from the shutdown half of
  `web/lifespan.py`, which imports it when the app is built, beside F746's breadcrumb): the daemon is exiting, so there is no turn loop to
  ask and no turn left to reach — the site hands each live run's own directory to the same
  writer, and the line is read by whichever leg reads that file next, the automatic resume or
  the next scheduled run. A declaration reaches the live library through `rsched/library/seed_sync.py`,
  add-only per entry, because the file-level seed sync cannot carry a block into a rule the
  library already has — which is how three wired points came to fire against zero candidates for
  three releases. `points.firing` is the
  one evaluator: it drops a candidate whose payload the point cannot carry, and treats a
  predicate that raises as "did not fire", never as a failed turn. TWO points can change what
  runs, which corrects the hook design's rule 2: `pre-action` prevents an action and
  `pre-finalize` defers a finish (the rung built after that rule was written).
  **The ENGINE's own face (D152 step 6).** The other half of his ask — "the hook system also
  should allow to extend the implementation of parts of the harness² features we already
  started" — means a FEATURE registering at a point, not only a routine's reminder or a
  library rule's assist. The finish gate is the first: `engine/finish/rungs.py` declares its
  rungs (`RUNGS`, keyed by the name each one records on its deferral) with the question each
  asks and the access policy each carries — top-level only, skipped on the reserved finish turn,
  asked on a revise leg — and `gate.check_finish` walks that table in order, asking
  `eligible(loop, ctx, key)` instead of writing that policy out again. `guard` is the
  mechanism's name in `points.Mechanism`. What it removed: five
  hand-written copies of `ctx.depth == 0 and not loop._finish_reserved`, one per rung, where a
  copy that dropped the reserved half would silently lose a budget-exhausted run the authored
  summary the reserve exists for — plus a second vocabulary, a hand-copied eight-key list of
  rungs in the friction counter beside a nine-rung ladder; `measures/frictions.py` is now handed
  the declaration. The
  two declared exceptions are readable for the first time rather than inferable from which `if`
  a check sits outside of: `jobs_owed` is asked at any depth and on the reserved turn (a child
  can hold jobs and one action settles it), and `unbacked_claims` is asked on the reserved turn
  but records an `error` event there instead of deferring, because a rejection would lose the
  summary. **What that guard counts as TAKEN is what EXECUTED** (D243): `loop.executed_kinds`,
  maintained beside `executed_actions` through the one predicate `donothing.grounds_a_finish`
  (live: `record_grounding`; resume: `grounding_from`). It used to be the kinds in
  `loop.turn_records`, which is appended BEFORE dispatch — so an action a reminder or a rule
  HELD, or one the reserved turn REFUSED, read as performed, and a summary claiming a report
  that was held and never re-emitted passed the very guard that exists to catch narrated,
  unperformed work.
- **A hook's payload may be an ACTION, not only prose** (`rsched/engine/actions/perform.py`) — a seam
  built and tested, which nothing in production wires yet (see the end of this item). It is the
  Claude-Code half of the same ask. The operator ruled on 2026-10-26: *"Any action. This includes
  utils and therefore scripts."* He named the ACTION VOCABULARY, so the payload is built on the
  seam that already runs an authored action with no model turn — `feeds.run_user_command`'s
  path, which slash commands have used in production: schema validate → `validate_action` against
  the run's workflow tools ∩ capabilities → `route.dispatch_action`. Two consequences fall
  out for free. A hook can never do what the FIRING ROUTINE may not, because `validate_action` is
  the model's own gate; and it must never reach `executor.dispatch` directly, because that path
  skips D39's secret-exposure gate (the bug that once let a DECLINED secret reach a util a slash
  command ran — `tests/test_hooks_perform.py` asserts the import and call graph, not just the
  behaviour). A performed action's observation is flagged `hook_action` with its point and its
  author, and increments `executed_actions`, so it grounds a later finish exactly as a command
  does. `ACTION_POINTS` is DERIVED: a point carries `action` iff it is not in `HOLDING_POINTS` —
  and that line is his SECOND ruling of the same day, not a conservative first cut: *"No veto
  ever — a hook performs and reports; only a hold (prose to the model) can stop an action."* A
  performed action therefore never changes control flow; `perform` returns an observation, never
  a verdict, and a failing action does not refuse the action the run was about to take. Stopping
  an action remains a `hold`, which TELLS the model and spends a turn on its decision — so
  `HOLDING_POINTS`' pin now records a decision rather than an open question. No mechanism
  performs through it in production today: the payload is honest in the registry and
  exercised by its tests.
- **A run resumes where it left off** (`run_routine(resume_from=…)`, `EngineLoop(resume=True)`): the
  transcript is replayed into the message list (`history.replay_messages`) with a fresh budget window
  (`budget_base_turn`); usage REPORTING stays cumulative across legs (`history.prior_usage` →
  `ctx.usage_base`; budgets ignore it). status.json's `budgets` block carries that base turn,
  the window's own count and both ceilings beside `turns_left`, and the runs table renders
  `348 (window 179/200, resumed at 169)` — without them a resumed run showed a turn count past
  its own `max_turns` beside a large "turns left" and read as a failed ceiling (F564/D155).
  **The RUN is told the same thing, once per turn** (D227): `turnwindow.budget_block` is the one
  reading status.json records and the `[BUDGET LEFT: …]` observation tail is rendered from, so a
  resumed leg reads `179 of 200 turns (this resume window, re-based at turn 327)` instead of
  pacing by a wall clock that counts the minutes it was not running. The **model can be switched mid-run** — a `control.json`
  `switch_model` signal applied at the turn boundary (`for_model` re-resolves every turn).
  It can also be written on a TERMINAL run (F837): `POST /runs/{id}/model` answers
  `armed_for_resume: true` and the run page keeps the control, because a run that died on its
  model otherwise could only be resumed onto that same model. Nothing new honours it — the
  signal is edge-triggered against `control-applied.json`, and the resumed leg's first turn
  boundary precedes its first completion (`tests/test_switch_after_death.py`).
- **A leg that died MID-ACTION says so** (D278, `engine/loop/unknownoutcome.py`). `assistant_action`
  is recorded before dispatch and the `observation` after it, so a kill between the two leaves
  an action with no result — and "continue from the last observation" invites the model to take
  an outward action twice. `boot` therefore answers each unanswered trailing action with an
  ordinary `observation` event (`unknownoutcome.record`, payload kind `outcome_unknown`): the
  outcome is UNKNOWN, check its effect before repeating it. No new transcript event type; the
  kind is in `donothing.NON_GROUNDING_KINDS`, so it can ground no `finish` and
  `history.seen_paths` cannot read it as a file the run saw; exactly-once falls out of the
  predicate, since after one resume the transcript no longer ends unanswered. A `finish` is
  excluded EXPLICITLY — `chain.take_turn` never observes it, so every ordinary run ends in an
  unanswered action by construction and a detection without that exclusion would fire on all of
  them.
- **"Once" survives a resume** (`engine/loop/guardscope.py`). The once-only guards — the hold
  ledger, each rule assist's single fire and the one assist finish deferral, the repos found
  clean, the verifier's one challenge per line, a reminder hold's one label and a re-driven
  finish's one payload, the eviction warning — plus two COUNTERS of the same scope (D245,
  the same module): how often each call has failed this run (the repair hint fires
  at the SECOND failure of one call, so a leg that forgets the first never fires it) and
  whether repeat-streak shedding has already disabled the provider's response format for the
  rest of the run — are in-memory ledgers, and boot REBUILDS each
  from the transcript events inside its GUARD SCOPE, the way `history.seen_paths` rebuilds the
  grounding set; each layer reads its own (`rebuild`, the counterpart of `configure`). The
  scope is one helper (operator decision, 2026-10-01): a routine's whole run, every leg of it;
  a conversation's current REPLY — the leg after an authored finish opens a new reply and starts
  them fresh, any other leg continues the reply that began after the last one. Where an event
  did not record its decision it now does, as a payload extension, never a new event type:
  `assists` on every event that carried a rule assist's line (the observation-moment assists
  are asked before their observation is recorded), `undo_point` on the write a clean repo let
  through, `evict_warning` on the warning's ENGINE NOTE.

## Endpoints (endpoints/) — transports, not agents

Chat-completion adapters implementing one `ChatEndpoint.complete(...)` (`base.py`; `transport.py`
holds the one POST and the tenacity retries on retryable `EndpointError`s — a 200 with an
unparseable body is one of them). Both honor
`ModelRef.effort` and report prompt-cache traffic as usage `cached_in`/`cache_write` (kept out of `in`).
The credential ladder (`credentials.resolve_api_key`: inline api_key → key_var in Secrets → key_env_file) has a label-only mirror over the same walk
(`api_key_source`) feeding the Settings card's "credential in use" line — which rung is
live, plus a shadow warning when an inline key hides a set secret; key values never leave the server.
The WRITE side of the same ladder lives beside it: an endpoints save reads
the submitted `api_key` in three states (absent and `""` keep a stored inline key, since the
editor submits the field blank; an explicit `null` clears it) and refuses a save that would
leave the endpoint with no rung resolving at all — but only when that save is what changed the
credential, so a keyless local backend and an endpoint awaiting its key both still save.
Two kinds:
- **openai** — any OpenAI-compatible API (OpenRouter, vLLM, an Otari gateway). Schema via
  json_schema (or `none`); degrades gracefully (retries without `response_format`/`reasoning` on a 400, and without
  `response_format` on a 503 that hides a schema-incapable backend). Caching
  is the provider's implicit prefix caching; `cached_tokens` is surfaced from usage details.
- **anthropic** — Messages API, direct or through a gateway (Otari, with CLIProxyAPI behind it for subscription
  authentication — docs/model-gateway.md). Schema via a single tool
  on plain `auto`, so a reply may chain CALLS — a FORCED `tool_choice` makes the configured effort meaningless
  (thinking is allowed only on `auto`, and the proxy strips thinking and effort from a forced
  call; measured 2026-10-08), so forcing is an endpoint's `tool_choice: forced` only, for a route
  validated that way (the Codex models). An `auto` reply no action can be read from is re-asked
  once forced in the same call (`stop_details["forced_reask"]`), so the shape 0.372.0 met cannot
  cost a run. Past actions are SENT as calls of the action tool and their observations as the calls'
  results (`anthropic_messages.native_turns`, on `auto` only), so the model reads its history as
  calls; should a reply carry actions as text beside its call — or several CALLS, which plain
  `auto` permits (F754: `parsed` the first, `parsed_rest` the others in wire order)
  — every one of them reaches the engine, which runs them in reply order
  (`engine/actions/replyactions.py` for the order, `engine/actions/chain.py` for the run). Message rendering — merging, media,
  calls, cache markers — is `anthropic_messages.py`; `anthropic_api.py` is the transport. Effort via `output_config`. Every
  optional field a model may refuse — the forced `tool_choice`, `output_config`, `temperature`,
  the `cache_control` markers — is degraded on a 400 that names it, one field per 400 until the
  request is accepted, and a reply no action can be read from names its content blocks in
  `stop_details["unread"]`. Sets `cache_control` breakpoints (tools +
  system static, a moving one on the last message) on CONVERSATION turns — ~0.1x reads on the whole
  prefix every turn. A ONE-SHOT
  call is not written: `cacheable` is derived from the task kind at the one seam every completion
  passes through (`instrument.CACHEABLE_KINDS` = {"turn"}), because a prefix that is never sent again
  would pay a 1.25x write for a read that never comes (measured: 0.3% read share on `llm_action`).
  It carries ONE marker, on the smallest prefix it has — the tool definition, else a 1,000-char
  leading slice of its first text (`anthropic_messages.claim_placement`), not
  none: the subscription proxy (CLIProxyAPI) adds its own breakpoints to any request carrying no
  marker, which had every archival call's whole input — 2.94M tokens across four — billed as cache
  writes.

**The engine's OWN subcalls go through one route** (`endpoints/subcall.py`): a completion the
engine buys for itself rather than for a run's turn — a decompose, a refusal classification, a
playbook distillation, a conversation's auto-label. Each of those sites used to hand-assemble the
same keywords off the resolved `ModelRef` and decide for itself what an EMPTY reply meant, which
is how the readers drifted apart: some raised, some reported a parse error about a reply that did
not exist, and the rest read nothing as an answer (F921 as a class). The route forwards the ref's
own `effort`, `temperature` and cap — so none can be dropped by a caller that forgets a keyword —
and raises `EmptyReplyError`, an `EndpointError` of the engine's `empty` class, unless the caller
declares `allow_empty`. It deliberately holds no retry, failover or schema repair: those are
policies the callers differ on, and folding them in would make one site's recovery another site's
surprise. One policy is shared on top of it: `endpoints/askjson.py` asks the system model for a
schema-valid object with one repair round and never raises, for the flows a person is waiting on (a
new routine's description, a settings recommendation). A run's TURN completion is not a subcall — it keeps `engine/models/completion.py`,
which carries the contract delivery the retry loop needs.

Whether that caching is actually WORKING is a measured reading, not an assumption:
`endpoints.usage.cache_read_share` divides reads by all cache traffic, the Stats tab carries it on
every slice, and a run finishing below half raises a `cache_read_degraded` health event. Reads on
their own cannot answer it — a transport that stopped resuming its session still serves the static
prefix from cache while re-writing the conversation every turn, which reads as healthy and bills
12.5x. See docs/run-analytics.md.


The **model catalog** (`config.ModelConfig`, `ServerConfig.models`) binds a provider model id to
an endpoint and owns the PER-MODEL attributes — `multimodal`, the `audio` / `video` modality
opt-ins (D192; plain booleans that inherit NO kind default, because no endpoint kind's models
all have ears), `context_tokens`,
`temperature`, `max_tokens` (each None inherits the endpoint kind default / the endpoint's own
value; `max_tokens` — the model's real OUTPUT limit, sent on every engine call — falls back to
`DEFAULT_MODEL_MAX_TOKENS` 16_384, and Settings flags unset/implausible values so "set correctly"
is auditable), plus `fallbacks:` — the ordered FAILOVER chain (catalog names, NOT transitive).
**Reasoning effort is NOT a catalog attribute**: it is a setting of its own, chosen where the
model is USED — `routine.yaml` `efforts: {role: level}` (a conversation's too), the server's
`system_effort` / `compaction_effort` — so one catalog entry serves
every level (the catalog once carried "Opus high", "Opus xhigh", … as one row per level, and
every routine wanting another level needed another row). The registry applies the role's level
to WHICHEVER model serves it, a failover rung included (`EndpointRegistry.for_model(kind,
models, efforts)`); a role with no model of its own runs the system model at the role's level,
else at `system_effort`. `config.base.EFFORT_LEVELS` is the one vocabulary
(`low|medium|high|xhigh|max`; the `openai` kind folds the top two into its own top level).
Endpoints hold only transport + auth + those DEFAULTS; `multimodal` is NOT on the endpoint (one
endpoint serves many models with different windows and vision support). Each **routine
references models BY NAME** (`routine.yaml` `models:` maps a role → catalog name): `main` (the
loop — and every spawned child's default), `tool_call` (a scoped model call), optional
`uncensored` — plus the two DECISION roles `decision` / `decision_media`, which name a decision
model (below) and fall back to the instance's decision defaults instead. A chat role left unset
falls back to an INSTANCE DEFAULT, resolved by the one pure rule
`config.base.role_default_model()`: `tool_call` prefers `system_tool_call_model` — the fleet-wide
default for the cheap half of the work (D230) — and every role, `tool_call` included while that is
unset, falls through to the server's single `system_model` (also a catalog
name). `uncensored` is the exception: it takes the fleet-wide `system_uncensored_model` and never
the system model (`config.base.uncensored_model`; `off` refers nothing for one routine) — the ONE model for pre-routine machine work (the clarify flow + workflow
generation/suggestion). `system_tool_call_model` SHIPS EMPTY, so nothing moved at the release:
before it existed there was no instance default for the role at all, and 31 of 32 routines
therefore resolved `main` and `tool_call` to one model — a `role_swap: cheap` turn saved exactly
nothing while the run believed it did. The swap itself (`engine/models/roleswap._resolve`) therefore
takes the routine's own `tool_call` only when it DIFFERS from `main`, and otherwise the instance's
tool-call default — a routine shipping `tool_call == main` still swaps down (F886). A single `child` call may override its model per call
(`model:` a role — main|tool_call|uncensored — or a CATALOG model name; D81, extended by
the 2026-08-22 order retiring the subroutine role. The `list_models` action shows the
catalog; an unconfigured `uncensored` or an unknown name is rejected with a teaching note). `EndpointRegistry.resolve(name)` /
`.for_model(kind, routine.models, routine.efforts)` / `.for_system()` produce a RESOLVED `ModelRef`
(endpoint, model id, the role's effort + the filled-in multimodal/audio/video/context_tokens/temperature/max_tokens) — the runtime
handle, no longer parsed from yaml. `supports_media(mime, *, multimodal, audio, video)` and compaction
(`ref.context_tokens`) take the resolved model's values; `complete()` gains a `temperature` kwarg.

**What media may ride a message at all** is `endpoints/media_types.py` (D192): ONE allowlist
mapping mime → MODALITY (`image` / `pdf` / `audio` / `video`), the size and pixel bounds, and the
`supports_media_type(mime, *, multimodal, pdf, audio, video)` core every adapter's
`supports_media` is built from. Before it there were two constants (a set of image mimes and a
lone PDF mime), so an audio or video file was refused by `guess_media_type` before any adapter
or fallback was asked — unreachable however the catalog was set. A file is carried natively only
where the MODEL's bit and the WIRE both say yes: the anthropic wire takes images + PDFs and
neither time-based modality; the openai wire takes images and AUDIO (an `input_audio` content
part, `endpoints/wire/openai_media.py`) and no video. A model not configured for audio/video gets no
vision-util fallback — that util describes pictures — so the engine refuses with the reason AND
`NATIVE_MEDIA_MAX_BYTES` (7 MiB raw, ~33% base64 inflation), which a video passes within seconds
of footage.
Editing a catalog model updates every routine that names it. **Failover** (`endpoints/failover.py`)
is two-level: a hard EndpointError anywhere (marked centrally in `InstrumentedEndpoint`) puts that
(endpoint, model id) in a 5-min process-local COOLDOWN, and every role resolution
(`for_model`/`for_uncensored`/`for_system`) picks the first not-cooling chain member — while the
engine's turn completion (`models/fallback.py`) additionally advances down the chain MID-TURN on a hard
failure, logging the switch as a transcript `error` event with a `failover` payload (never a new
event type) and stamping each turn's `usage.model` with the model that actually served it, so
status.json (`ctx.main_model`) and spend attribution stay truthful. Advancing is forward-only
within a run, with ONE exception: with nothing usable left ahead of it the chain looks back once
rather than reporting itself exhausted, taking a member whose cooldown has lapsed and whose
failure was not an allowance it cannot get back (`failover.next_after`; such a switch is marked
`last_resort: true` in the payload). Nothing reachable in either direction → the run fails exactly
as before; models without `fallbacks` behave exactly as before.

**Decision models** are a separate catalog (`config/decisions.py`: `decision_endpoints`,
`decision_models`, the `decision_model` / `decision_media_model` defaults) with a separate
transport contract — evidence + typed questions in, probabilities out (`endpoints/decisions.py`,
one adapter for the one wire protocol: `SystemOneDecisions` for TypeSafe's Jev, direct, through
OpenRouter or an Otari gateway, and the predator server). No chat role
resolves into one and a typed question (`endpoints/decisions.py`) reaches nothing else; an
instance with none configured never shows a run the kind. A call is recorded through
`instrument.observe_call`, so it shows in the activity dock like a completion, and its usage folds
into the run's budget. See docs/decision-models.md.

## OAuth connections (connections/)

A **connection** lets a routine act against a third-party service (Notion first) on behalf of an
external account. It is a RESOURCE binding like models/fs_roots — the routine.yaml `connections:`
map (provider → account label) IS the grant; no run creates or changes one, and there is no
capability layer. **Consent + refresh live in the daemon/web process** (a headless sandboxed run
can do neither — consent needs a browser, refresh must WRITE the token store); a run only READS a
short-lived access token from disk (the engine↔daemon boundary is filesystem-only). Pieces:
`connections/providers.py` — the provider registry (non-secret endpoints + flags; Notion implemented —
auth-code + PKCE, long-lived token, no device flow; Google/Slack scaffolds; OAuth app creds in the
Secrets store as `<PROVIDER>_OAUTH_CLIENT_ID`/`_OAUTH_CLIENT_SECRET`). A `scoped` provider
(Google/Slack) reads its consent scopes from `<PROVIDER>_OAUTH_SCOPES` (`authorize_scopes`);
`authorize-start` ERRORS if that secret is unset — no hardcoded scope fallback, so a connection can
never silently consent to a narrower set than configured (`scoped=False` Notion sends no scope param).
`connections/store.py` — the
daemon-owned connection store (one `connections.json` beside `config.yaml`, keyed
`<provider>:<account>`, atomic 0600, metadata-only listing, single writer + a lock;
`tokens_for_routine` maps a routine's bindings → env vars). `web/connections/card.py` — what the
Connections card shows and saves. `web/connections/oauth.py` — the flow (pending consents in
`flows.py`):
`authorize-start` (authed, mints PKCE + `state`) → the user consents → the PUBLIC `GET
/oauth/callback` (mounted WITHOUT the bearer dep, like the webhook ingest, `web/routines/webhooks.py` — the unguessable
per-flow `state` is the CSRF guard) exchanges the code and writes the connection; the new
`ServerConfig.public_url` (the external https base a browser reaches this instance at) builds
the redirect_uri.
`daemon/oauth_refresh.py` (`OAuthRefreshManager`, started by each scheduler tick and run beside it,
one pass at a time, so a provider that is down never holds a fire) refreshes EXPIRING tokens near
expiry, persists rotation and flags `needs_reauth` on
rejection — which badges it in Settings → Connections, the only notification there is (0.230.0
deleted every implicit outbound send) — a no-op for non-expiring providers (Notion). A refresh
that RAISES is contained per connection by `daemon/tickguard.ItemGuard` (as in the trigger,
one-shot and lane-run managers): the rest of the pass runs and `scheduler_tick_error` names the
connection key ONCE until it next refreshes. A failure EARLIER than any connection (an unreadable
store, a provider lookup that throws) has no item key, so `daemon/tickguard.PassGuard` covers it
in this manager and in the trigger, one-shot and lane-run managers: one `scheduler_tick_error` with
`routine: (daemon)` naming the manager, filed once and cleared by the next pass that COMPLETES —
before it, each of them wrapped its whole tick in a bare `except Exception` log line.
The MODEL credentials are deliberately NOT watched here (0.606.0; Mark, 2026-11-24: "we don't
need any mention of subscriptions in routine-scheduler"). An endpoint in this product is a
TRANSPORT and nothing more: which subscription login serves a model behind the gateway, whether
it is still signed in, and how much of its window is left are the gateway's own facts, read on
CLIProxyAPI's management panel. What that costs is on the record rather than implied: a
a daemon watcher used to read the proxy's account list every ten minutes and file a standing
blocked-work condition when a login died, because one expiring claude-proxy token failed eight
routines at turn 0 inside two minutes. Without it that failure mode is visible as those runs
failing, not as a warning beforehand.
**Engine injection**:
`utilcall.do_util` resolves the routine's bound connections to `{<PROVIDER>_ACCESS_TOKEN: token}`
and passes them to `utils_run.run_util` as `extra_secrets`; `childenv.util_env` injects each ONLY if the
util declares the var — so a token reaches a util iff the routine binds the connection AND the util
declares the var (the `notion` util declares `NOTION_ACCESS_TOKEN`). See docs/oauth-connections.md.

## Secrets — two scopes (secrets/store.py)

`secrets.env` beside config.yaml is the CENTRAL store: instance-wide names, so exposing one
to a routine is a decision (the four-state `secret:<NAME>` grant). `secrets.d/<slug>.env` is
a routine's OWN store (D103, operator decision 2026-08-26 — R497): `SFTP_USER` means
something different to every routine that has one, and one flat namespace forced them either
to collide or to be spelled by convention. A scoped secret is owned by its routine —
implicitly exposed to its runs, invisible to every other routine, and SHADOWING a central
value of the same name (it rides `exec_env.extra_secrets`, which wins the `childenv.util_env`
merge). The exposure gate therefore subtracts a routine's own names before deciding anything
(`exposure._own_secrets`), and CAPABILITIES lists the two sets apart so a run never spends a
turn requesting what it already holds. Both scopes stay under the declared-only rule. Write
surface: Settings → Secrets for the central store, the *Own secrets* section for the scoped
one — on the routine page and, since D216 rank 1, in a conversation's capabilities panel, one
router for both (`web/routines/secrets.py`); values write-only in both scopes, names only on
the way out. A conversation's slug keys the scoped store exactly as a routine's does, so the
engine always injected `secrets.d/<conversation-slug>.env` — the parity that was missing was the
write surface, each home resolving its slug through its own registry rather than a widening of
`routines/lookup.routine_info` across homes. Scoped stores live under the CONFIG dir, never in the routine dir, which is
`git add -A` autocommitted and auto-pushed; archiving a routine drops its store, so a
credential never outlives its owner or is inherited by a slug's reuse.

## Remote machines (rsched/machines/)

A **machine** lets a routine run commands and move files on an SSH host (a GPU box, a build
server) — hardware the daemon box lacks. Like connections, it is a RESOURCE binding, not a
capability: the instance-wide `config.yaml` `machines:` catalog (`ServerConfig.machines` →
`config.MachineConfig`: host/user/port/`key_var`/`host_key`/workdir/description/tags) is
operator-only, the routine.yaml `machines: [names]` list IS the grant, and no run creates or
changes either. **No secret lives in the catalog**: `key_var` names a Secrets-store key holding
the private key (the one credential); `host_key` is the server's PUBLIC key, verified STRICTLY at
connect (paramiko `RejectPolicy` — no TOFU in a headless run). Pieces:
- **`machines/bindings.py`** — `machines_for_routine(names, catalog)` resolves a routine's bindings + the
  Secrets store into two env vars: `RSCHED_MACHINES` (non-secret connection metadata) and
  `RSCHED_MACHINE_KEYS` (`{name: PEM}`, a credential — its name ends in KEYS so the util-authoring
  gate forces its declaration). `machine_env_vars()` keeps both out of the Settings "needed
  secrets" list (like `connection_token_vars()`).
- **The reserved `remote` util** (`util-seed/utils/remote`, paramiko; needs the new
  `remote-machines` permission → `requires: utils: [remote]`, the reserved-util mechanism —
  which is what `shell` used until 0.287.0 promoted it to an action kind): `list` / `exec` (short blocking) / `submit`·`status`·`logs`·`cancel` (DETACHED jobs
  for long GPU work — a setsid process group, killable; `--notify-webhook <the routine's own
  trigger URL>` lets the job ping the routine on completion instead of polling) / `push`·`pull`
  (SFTP) / `scan-host` · `pubkey` (the public half of the key a run presents, to install on
  the box) · `test`. Host keys pinned; a mismatch refuses.
- **Engine injection** mirrors OAuth: `exec_env._machine_env(ctx)` (merged with `_connection_env`
  in `extra_secrets`) passes the two vars to `run_util` as `extra_secrets`, under the SAME
  declared-var gate — a key reaches a util iff the routine binds the machine AND the util declares
  the var. Bound machines are NAMED in the prompt's CAPABILITIES section (`capabilities_digest`),
  so the model knows its hardware without a discovery turn.
- **Filesystem shares** (`MachineConfig.share`): compute crosses via `remote exec`, the FILESYSTEM
  via an sshfs mount. A bound machine whose catalog entry sets `share` gets that remote dir mounted
  at `<routine>/mnt/<name>/` for the run — so ordinary filesystem utils act on remote files with no
  transfer (`machines/mounts.py` `mount_routine_shares` / `unmount_routine_shares`, hooked in a try/finally in
  `runtime.run_routine`). The **engine** mounts (unsandboxed, like OAuth consent) so the key never
  enters a util; key + pinned `known_hosts` go to a daemon-private `<config>/.mounts/` dir the
  sandbox keeps invisible. The routine dir is already a sandbox write root and a Landlock rule on it
  COVERS the sshfs sub-mount (verified empirically) — no sandbox change, no `remote-machines`
  permission needed (that gates the compute util, not the filesystem). `mnt/` is gitignored so the
  autocommit never slurps the remote FS; mounting is best-effort (unreachable/no-sshfs → warn +
  proceed) and a crashed run's stale mount is cleared before the next remount. A mount is PROVEN
  live before it is advertised (R514): sshfs daemonizes, so exit 0 is not a usable share, and the
  pre-created mountpoint dir otherwise reads exactly like an EMPTY share. `mount_routine_shares`
  polls `mount_is_live` (a real mount whose root reads; `ENOTCONN` counts as dead, not empty), and
  returns `(mounted, {name: reason})` — a share that never came up has its empty mountpoint dir
  removed and is reported to the run in CAPABILITIES as `SHARE NOT MOUNTED`, so an unmounted share
  can never be mistaken for an empty one. Docker: `sshfs` in
  the image + `/dev/fuse` + `CAP_SYS_ADMIN` + apparmor:unconfined in compose (inert without a share).
- **`web/settings/machines.py`** — Settings → Machines CRUD + `scan-host` + `test` (the last two
  run the real `remote` util server-side with `base_policy`, so what Settings proves is what a run
  gets); the setup WIZARD's routes are `web/settings/machine_access.py` — `key` (the daemon
  generates the login key into Secrets, `machines/access.py`), `install-command` (the one line to
  paste) and `install` (that line over a one-time password login with the pinned host key,
  `access.run_with_password`, system `ssh` + askpass); routine-page binding via `routines/patch` PATCH `machines` (catalog-validated). `STRIP_VARS`
  now also scrubs `SSH_AUTH_SOCK`/`SSH_AGENT_PID` so a forwarded agent can't bypass the binding;
  `~/.ssh` stays sandbox-invisible (keys come from Secrets, not disk). The operator helper
  `deploy/setup-remote-agent-user.sh` provisions a hardened login on the remote host (no sudo,
  key-only, its OWN home co-owned by an admin, root-owned authorized_keys, video/render) so the
  util never logs in as an admin account. See docs/remote-machines.md.

## Routines on disk

A routine dir (`~/routines/<slug>`) owns its recipe — a run NEVER follows library prose directly
(the recipe is materialized in at creation; deliberate, narrow exceptions read the library AS DATA
mid-run: subtask/spawn materialization, gated in-run workflow generation, `read_rule` reads,
and the capabilities digest's catalog listing):
- `routine.yaml` — `description` (one-line UI summary, always present), schedule (cron + tz;
  a `tz` left out is the server's zone, `config.timezone.default_tz` — the zone the console edits in; a
  fixed time the clock repeats when daylight saving ends fires once, `rsched/scheduling/firetimes.py`),
  `workflow: {library_slug, library_commit}` (provenance only), `models:` (role → catalog model NAME:
  main / tool_call / uncensored / supervisor — the last one the escalation ladder's overseer,
  falling back to `main` when unset, D164), `connections:` (provider → account label — OAuth
  connection bindings, a resource like models; see OAuth connections above),
  `permissions:` (held CONDUCT docs) + `capabilities:` (the engine-enforced surface: `actions`,
  `utils`, the approval dials `confirm` / `rule_confirm` / `remind_confirm` / `config_confirm`
  (the last carries its own ladder — `rsched/permissions/configdial.py`, `always | own_fields | never`) and
  the
  levels `runs` /
  `reminders` — both user-changeable only, side by side on the routine page with cascades between
  them; a child run picks its pattern from the catalog and never drafts one),
  `budgets:` (max_turns — ONE resume WINDOW, which a resume re-bases (`budget_base_turn`), so it
  is NOT a ceiling on a run / max_total_turns — the RUN-SPANNING cap over every window, which
  defaults to 3x max_turns (`engine/budgets/ledger`) rather than unlimited, an explicit value
  winning, `-1` included / wall_clock_min /
  total_tokens / max_cost (whole-$ ceiling on NOTIONAL spend — `endpoints/usage.dollars_spent`:
  `usage["notional"]`, stamped on every completion at the pricing seam whatever transport carried
  it, and the provider's own billed figure wherever one is reported. It read `usage["cost"]`
  alone until F758, which exactly one adapter then wrote and no `anthropic` endpoint did, so the
  ceiling bounded nothing on the route most routines inherit through `system_model`) — the last
  four honor -1 = unlimited — / subruns /
  subrun_depth / ask_timeout_min — all editable in the UI, creation flow + routine page), `fs_read_roots` / `fs_write_roots`, retention —
  budgets/fs-roots/schedules are resources, never capabilities; `improve: false` opts the routine
  out of the routine-improver's passes (default: included); `triggers:` — event-driven fires
  alongside cron (docs/triggers.md): one canonical list of `{id, type, cooldown_s, …}` entries
  (`webhook` is the one type — server-generated URL token IS the auth; a later type arrives with
  its watcher, never as a reserved name), validated in `rsched/scheduling/triggers.py`, added, edited and removed in the routine
  page's Triggers section and saved by its one accept (never by a run; the library-sync
  routine's export REDACTS trigger tokens).
  `ladder:` — the ESCALATION LADDER's user half (`engine/oversight/ladder.py`, `dispatch.py`, `directive.py`):
  `enabled` (default **false**, so no live routine is supervised until someone opts it in) and
  `rung_height` (default 3 — the ladder's HEIGHT IN RUNGS, i.e. the recursion limit; a SEMANTIC
  ceiling: by the third rung the distinct questions are exhausted, and it is additionally floored
  by `budgets.max_child_depth`). It is config and not
  tuning because authority over being watched is the user's, not a meta-routine's; every
  unreadable value degrades toward OFF, since `true` is the field's only dangerous value.
  **Where a rung is VISIBLE**: four transcript event types (`oversight_dispatch`,
  `oversight_directive`, `oversight_skipped`, `oversight_no_directive` — in `EVENT_TYPES`, so the
  console and `run-once` both render them), the directive's prose as a `user_injection` carrying
  `via: "oversight"` (which is what lets a reader tell a rung from the operator), the sub-run tree's
  `↑` for the `oversight` child mode, and the run rail's **oversight strip**
  (`readmodels/run_view/ladder.py` → the run detail's `ladder` field → `views/run/ladder-strip.js`),
  a section added only for a run that HAS a rung.
- **The attention block** (D289) takes the same path one layer above the narrative:
  `readmodels/attention.py` → the run detail's `attention` field → `components/decisions/attention-block.js`,
  mounted as the FIRST thing in the run page's transcript column; the same rows lead each routine
  card (`last_run.attention`, `components/decisions/attention-compact.js`) and each open Decisions card's
  context (`decisions/window.with_attention`, the asking run's rows minus the card's own ask). The
  seven classes are the operator's own list in his own order ((a) context to decide … (g) dead
  end), four DERIVED from what the engine already records and three MARKED by the run because
  nothing records them — the finish's `attention` field (`engine/actions/finishfields.py`), which refuses
  a mark in a derived class at the action seam and lands the rest in `status.json`; a row
  carries `text` and `detail` rather than an id, because his requirement was that a row be
  self-contained. `attention_for_runs(home, run_dirs)` reads the health stream ONCE for many runs
  and memoizes on its fingerprint, so a surface folding one run per routine costs one stream read
  per refresh and not one per card. An empty list renders NOTHING: a run with nothing for him
  reads exactly as it did before the block existed.
  **Where a rung is SWITCHED ON**: the routine page, in the two groups its two authority classes
  belong to — `ladder` under **Limits & reach → Oversight** (config, so it saves through the
  page's one accept bar, and the section names `budgets.max_child_depth` when that already caps
  the depth being chosen), and the interval knobs under **Models → Rung intervals** beside
  Deliberation, the other tuning key (`components/settings/ladder.js`). **A CONVERSATION switches
  it on from its capabilities panel** (D216 part d), through `ladderPanel` — the same two controls
  as one block, since a conversation saves on commit and has no accept bar to split them across.
  The engine never gated the ladder on being a routine (`ladder_settings` reads `ctx.routine`,
  and a conversation IS a `RoutineConfig`), so what was missing was the surface and the PATCH
  vocabulary: `ladder` and both knobs are now in `CONVERSATION_PATCH_FIELDS`, and
  `patch_merge.validate_tuning`/`apply_tuning` are shared by both PATCHes so the engine's floor
  is applied once rather than copied. All three are in the
  settings vocabulary (`settings/fields`), so a PATTERN may carry them — a family of routines that
  should be supervised is exactly what a pattern says — and the page marks an override like any
  other field. An empty `oversight_turns` shows the number the engine will DERIVE rather than a
  blank that reads as zero; clearing it sends `0`, which the endpoint writes as a REMOVAL from
  `tuning.yaml`, because absence is that knob's one spelling of its derived default (the routine
  PATCH dumps with `exclude_none`, under which a null would read as "not sent").
  **The overseer's model is a ROLE** (D164, shipped 0.430.0): `supervisor`, the fourth of
  `config.base.MODEL_KINDS`, resolved by the one pure rule `config.base.supervisor_role()` —
  its own model once someone configures one, else the routine's `main`, so leaving it unset is
  exactly the behaviour `ladder.escalate` had when it pinned `"model": "main"` in code. The
  operator accepted what comes with it: an overseer weaker than the worker it reads becomes
  configurable. It falls back to `main` and NOT to the server's system model, because an
  overseer resolved to a model nobody chose for this routine judges with less context than the
  run it judges.
  **A blank picker says the default its own role resolves to** — the four roles do not share
  one (`static/views/routine/settings/models.js`, `blankLabel`): main falls back to the server's
  system model, `tool_call` to the instance's `system_tool_call_model` when one is set and to the
  system model otherwise (D230), `supervisor` to this routine's `main` (following the main picker
  live, before any accept), and `uncensored` to the instance's `system_uncensored_model` — or, with
  none set, to NOTHING: referral off, never the system model (`config.base.uncensored_model`).
  While a fleet default exists the uncensored picker also offers `off`, the one way a routine
  refers nothing.
  One template for all four is how the supervisor row shipped claiming the system model while
  its own description beside it said "blank = main". A CONVERSATION's header carries the
  supervisor picker too (D216 part d) — and had to, because `validate_models` REPLACES the role
  block wholesale: the header builds its PATCH body from the pickers it shows, so a `supervisor`
  written into a conversation's `routine.yaml` by hand was erased by the next model save.
- `tuning.yaml` — the routine's machine-tunable BEHAVIOR parameters, classed with the RECIPE
  (editable by a routine holding `write_recipe`; config stays sealed — the file boundary IS the
  permission boundary). Today: `deliberation:` (terse|standard|deliberate|think-on-paper — how
  much thinking lands on paper: words the say contract, `engine/prompt/deliberation.py`; creation-suggested
  per task, slider on the routine page / conversation header, mid-run via control.json
  `set_deliberation` from the run view); `ladder_turn_interval:` (`n`, default **50** — turns
  between escalations, a CEILING on the interval and never a metronome, since three events pull a
  rung forward) and `oversight_turns:` (a rung's OWN pinned turn cap; unset it is DERIVED as
  `n // 2 + 1`, floored at 4). The two ladder knobs are tuning rather than config exactly so a
  meta-routine can raise `n` for a routine whose supervisor keeps answering `continue`, on
  measured evidence. The derived cap is a sublinear read plus a constant judge: `= n` prices a
  rung's fixed judging as if it scaled (the 2×-the-worker ceiling the design calls its deciding
  objection), a fixed cap starves the read at large `n` into `oversight_no_directive` —
  supervision that silently does nothing. Absent file = defaults;
  `config.load_tuning`/`write_tuning` are the one reader/writer pair, and a key not in
  `config.base.TUNING_KEYS` is reported and dropped, never applied — by BOTH halves (F759):
  the writer holds its RESULT to the same vocabulary and returns what it dropped, because a
  writer that merges a renamed key forward makes the loader's report permanent and unreachable
  (a null clears a key someone can still name; a key outside the set cannot be named at all).
  The same rule covers the two partial-block mergers behind `PATCH /routines/{slug}`
  (`settings/patch_merge.py`, `ladder` + `run_gate`): an unknown key in the PATCH stays a 400, a
  stale key in the STORED block is dropped from the merge, and the response names it under
  `repaired` so a repair is read from the observation. Without it a rename left a routine
  unrepairable through the API — and unsavable where the merge is `extra="forbid"`.
- `main.md` — the workflow **decomposed and materialized into this routine** (an entry state-machine that
  routes to `stages/<name>.md` modules, read on demand) with its `## Done when` — what one finished run
  leaves behind, accounted at every main finish — and, where the operator named prohibitions, `## Never`. The clarified instruction is only a transient compile SEED —
  decomposed into the stages at creation and NOT persisted (a routine carries no `instruction.md`);
  the stages are the sole source of truth. The rules themselves are NOT here: they live once in the
  library and the run reads them with `read_rule`.
- `tasks/<id>/` + `state/jobs.json` — only for a routine with the `tasks` SETTING on
  (docs/jobs.md): each task's WORKSPACE (often a whole former routine — its own `main.md` +
  `stages/`, sealed as recipe; its state files, scripts and `.memory/`) and the engine-owned
  store holding the tasks, their checkpoints and the current run's processing ledger. An OPEN
  task's workspace is the run's working directory (`run_context.work_dir`), and
  `engine/jobs/ledger.py` holds the run's finish until every task due in it has a checkpoint.
- `scripts/<name>.py` (`rsched/execution/scripts.py`) — the routine's OWN persistent helper scripts:
  PEP 723 + the util docstring-header standard minus the catalog lines. There is no model
  channel — a judgment call belongs in the recipe — but the library IS reachable: the utils
  a script names on its `calls:` line resolve through `gu` exactly as a util's own siblings
  do, and `calltree.util_needs` folds their `secrets:`, `net:` and `fs:` into the script's single
  jail and env (`scripts.needs`). Access is DECLARED-ONLY: a script naming no calls gets no
  `GLOBAL_UTILS_HOME` and no `gu` on PATH, and `scripts.call_problems` refuses one that
  execs an undeclared sibling or declares a util the library does not have, rather than let
  it run without the secrets and network that declaration would have carried. Deliberately
  TOOLING, not a
  co-equal interpreter: the recipe stays the single interpreter of the task and delegates
  judgment-free sub-steps (polling, parsing, calculations, fixed artifacts) so a repeating
  step is written once and re-run for free. Run via the `script` action — a BASE kind every
  routine holds since 0.369.0, with no capability and no approval dial. WHICH INTERPRETER runs it
  is `rsched/execution/scriptenv.py`'s subject (F764): a script declaring no PEP 723 dependencies runs on
  the engine's own interpreter — nothing to install, so nothing to build, the precedent
  `scheduling/gates/prepare.py` already set for a dependency-free `admit.py` — and one that declares
  any gets a persistent venv at `<routine>/scripts/.venv`, its deps installed into it on first
  use (net-open build step, R40's prewarm rationale), gitignored against the `git add -A`
  autocommit. The venv is INSIDE `scripts/` because D179's own-dir seal mounts the routine dir
  read-only and only its EXISTING unsealed children read-write (`ownseal.writable_children` — a
  Landlock rule needs an inode), so a subprocess could never create `<routine>/.venv` at all:
  that is why `script` had never worked for a routine without a hand-made venv (R2887, R2891,
  R2892), and why it was a placement bug and not a missing grant. The jail is the run's fs roots (recipe and script read and
  write the SAME files) PLUS the private stores its declared utils claim on their `fs:`
  lines (`scripts.callee_fs_paths`, 0.329.0 — `sandbox.wrap` subtracts every util's private
  store from the wholesale mount, and a script execing `gu whatsapp` got the session
  directory subtracted and never re-admitted, F465); the env carries ONLY the granted secrets the script's header
  `secrets:` line declares, plus whatever its declared utils declare (`NAME?` = optional,
  withheld when not granted and named in the observation's `[note]`, as for a util; a
  declared, present, still-undecided secret files the util call's blocking exposure ask, over
  the transitive set). Authored by
  the run itself with `write_file` (an own-dir write; the repo's autocommit versions it) or
  by the user; no approval dial — the blast radius is a subset of the routine's own
  sandboxed permissions. The capabilities digest lists the routine's scripts. A child's own
  dir is its workspace, which holds no `scripts/`, so the routine's helpers are the parent's
  to call.
- `.util_outputs/<run-ts>/t<turn>-<util>.out|.err` (`engine/observations/outputs.py`) — util output too large for
  the observation that carried it, saved in full instead of destroyed. A util's stdout is captured up
  to 1 MB (`process.OUTPUT_CAP`) and then cut to its 8k head for the observation (stderr keeps
  head and tail), and the
  transcript records the TRUNCATED payload — so that band had no survivor, and re-running is not the
  same data for a fetch, a paid call, or a mailbox read. ONLY truncated output is kept: an output the
  observation carried whole is already in the transcript verbatim. The pointer rides the observation
  that lost text (so the store needs no index), earlier runs' spills reach the next run through
  the state digest, and reads are ordinary `read_file` — which pages by line window, making a big
  output cheaper on disk than it ever was in context. Engine-owned and read-only for the run (like
  `runs/`), gitignored on first use (the run-end autocommit is `git add -A` and util output can carry
  tokens), never search-indexed, pruned to the last `KEEP_RUNS` runs.
  The run-end autocommit (`engine/finish/autocommit.py`) also leaves out any file at or over
  `OVERSIZE_BYTES` (20 MB) and files an `oversize_state_file` health event per file: the routine
  repo is mirrored into the library and PUSHED, and one 223 MB inventory a run wrote to `state/`
  blocked every library push for days (the mirror's history had to be rewritten to drop it). The
  file itself is untouched — only the commit skips it. A run-end commit that does not land files
  `commit_failed` against the run and leaves the files for the next run's commit (Git writes,
  below).
- `.doc_cache/<sha256>.md|.json` (`engine/files/docread.py`) — the documents `read_file` CONVERTED. A
  PDF, docx, pptx or xlsx (known by its magic bytes: `%PDF-`, or an OOXML zip carrying
  `[Content_Types].xml`) is no longer refused as a binary: the engine runs the library's
  `doc-read` util on it — in the run's own jail, `offline` (TCP denied although its `calls:
  vision` makes the tree outbound) and with no secret — which writes layout-aware Markdown
  (pymupdf4llm for a PDF, one `<!-- page N of M -->` line per page; markitdown for Office), and
  `read_file` pages that file exactly like a text file. The util does NOT write into this cache
  and cannot: the cache is inside the routine dir and `ownseal.sealed_names` withholds
  `.doc_cache/` from every jailed subprocess (D179), so the engine's own cache directory is
  invisible to the process it asks to fill it — and Landlock has no deny rule to make an
  exception with, nor does creating the file engine-side first help, because the util
  atomic-writes a temp file BESIDE its `--out` target and so needs CREATE in the target's
  PARENT. The util is therefore handed a private drop directory in the system temp dir (the one
  tree `sandbox.toolchain` mounts read-write for every util on every run,
  `docread.DROP_PREFIX`) and the ENGINE moves the result into the cache, where its own write
  was always legal; the drop dir goes in the call's `finally`, and one a killed conversion left
  behind is swept by the same `_prune` that sweeps a half-written cache dotfile. Until 0.462.0
  the util was handed the cache path itself, so every FIRST conversion of a document in a
  routine dir died with `[Errno 13] Permission denied` on a `.<digest>.part` sibling — silent
  for as long as it was because a cache HIT returns before the util is reached. The observation says
  it is a conversion, names the pages converted (at most `docread.MAX_PAGES`, 200, per conversion —
  the rest are named with the util call that reaches them) and the pages with NO TEXT LAYER (a scan
  is reported, never silently OCR'd; the util's `--ocr` sends only those pages to `vision`). The
  invariant that `read_file` never materialises a file holds: the util streams to disk, the engine
  streams from it, and the source is hashed in 1 MiB chunks — so a document over `READ_MAX_BYTES`
  is converted rather than refused (what is read is the converted text). Keyed by the sha256 of
  the BYTES, so a re-read or the next window converts nothing and a changed file converts again;
  a failed conversion (util missing, failing, timed out) is never cached and falls back to the
  binary refusal with what failed appended. Engine-owned and read-only for the run, gitignored on
  first use (`paths.ensure_gitignored`, the one helper every such store uses), never
  search-indexed, pruned to the `KEEP_DOCS` (32) most recently read.
- `LEDGER.md` + `.ledger/` — the routine's PROCESS RECORD, written by the ENGINE and never by a
  run (P1, `rsched/runs/ledger.py`). At the close-out every ending shares (`closeout.finish_run`,
  after result.md and before the autocommit) `engine/finish/ledgerentry.py` appends ONE entry per
  finished depth-0 routine run leg: `### <run_ts> · <status> · <n> turns` (a resumed leg
  `### <run_ts> · leg <n> · …`), the finish summary verbatim, then `Accounting:` (one line per
  accounting entry) and `Recipe revisions:` (one line per `RECIPE REVISION:` line), each block
  only when non-empty. A child keeps none (its record is its hand-back), a conversation keeps
  none and is no longer seeded one (its record is its transcript), a detached task keeps none.
  ROTATION is the engine's too: when the ENTRIES pass `MAX_BYTES` (32 KiB) the oldest WHOLE
  entries move to `.ledger/<YYYY-MM>.md` until at most `KEEP_BYTES` (16 KiB) remain, never fewer
  than the newest. An entry boundary is the engine's own heading shape and nothing else, so the
  PREAMBLE — everything above the first such heading: the title, a frozen brief, every
  hand-written section from before the engine took the file over — is never moved, edited or
  shown in the digest, whose ledger section is the earlier ENTRIES less the last run's own (its
  result is printed just above). SEALED in both layers like `.memory/INDEX.md`: the file-action
  gate refuses a write, edit, delete or move of either (its `rsched/sandbox/sealtable.py` rows, the
  observation `sealtable.LEDGER_REFUSAL`), `ownseal.sealed_names` withholds both from every
  jailed subprocess, and the operator's file endpoint refuses them by name.
- `state/`, `inbox/` (daemon/web drop messages + answers here; a message's **`via`**
  is a CLOSED set, `messages/channels.VIAS`, validated by the one writer `inbox.file_message`, and it
  is not a label but the SWITCH that decides when the message is consumed, whether the post-finish
  reap may resume a finished run for it, whether the conversation surface offers it as the
  operator's own editable text, and whether it counts as the user having spoken —
  `channels.MACHINE_VIAS` is the one answer to "did a PERSON write this", read by `ctx.user_replies`),
  `questions/pending/`
  (a message is written by ONE function, `messages.inbox.file_message`, with a deterministic
  `name=` stem per channel — `trig-<event>`, `once-<id>`, `branch-<slug>-<ts>`, `bg-<taskid>` —
  and every SCANNER selects `msg-*.json` rather than "every file that is not `answer-*`",
  because `paths.atomic_write` creates its temp file IN the target directory; the directory's
  SECOND shape, `answer-<qid>.json`, has its own one writer `messages/answerfile.write` — a
  separate seam because an answer carries no `via` and must never buy a run, and one that
  refuses a record neither reader would consume, D143 — and `tests/test_policy_inbox_writer.py`
  allow-lists exactly those two writers with the invariants each holds)
  (the ONE decision-record shape: {mode, type, default, expires, request?} — asks, util approvals
  and access requests alike; `routine.yaml` additionally carries the `grants:` decision rows:
  deny-forever tombstones for any entity + secret exposure, written only by the web — and
  CLEARABLE from the subject's own surface either way, BOTH SIGNS: the routine page's
  *Declined access* draft and its *Secret exposure* dial, or a conversation's capabilities
  panel through `web/conversations/grants.py`, which clears one named row per press —
  `declined` for the false rows (F783) and `grants` for the allow-forever true rows the
  conversation HOLDS (D216 rank 1), sign-locked so neither half can touch the other's rows;
  either clear lands the entity on undecided),
  `runs/<ts>/` (transcripts + status.json incl. usage/turns/elapsed_s + the finish `outcome` —
  `state` folds a partial finish into "finished", the outcome field keeps it distinguishable —
  the dashboard's sortable per-routine stats AND its run-history **heartbeat strip**
  (`views/routines/heartbeat.js`: last 15 runs per card/row via the cards' `recent_runs`, green ok /
  amber partial / red failed / grey aborted, height = tokens, click opens the run). status.json
  also carries `recipe_commit` (the recipe VERSION that produced the run: the last recipe-touching
  commit, stamped at run start by `recipe_versions.current_recipe_commit`, which first snapshots any
  uncommitted recipe edits — the improver's — into a recipe-only commit; null for unversioned
  dirs), `utils` (per-util outcome counts) and `asks_deferred`; gitignored, keep-last-N with gzip).
  The engine commits the working dir
  automatically — routines never run git themselves. **Recipe health** (`run_health.py`, the
  routine's development view `#/changes/<slug>` + `GET /routines/{slug}/health`) carries three folds over the durable usage records:
  `regression`, keyed on recipe version, flagging the newest recipe change when the runs after it
  are clearly worse than the runs before; `trend`, the same thresholds keyed on TIME, which is the
  only way a shared library-rule revision can register at all (it reaches every holder at once and
  moves no recipe commit anywhere); and `endings`, how this routine's partial finishes actually
  ended — `budget_exhausted` versus `run_partial`, a split the usage stream cannot make because
  both land there as `partial`. Deterministic thresholds, each constant justified in the module —
  see docs/run-analytics.md. `trend` is also PUSHED at run end as the `cost_trend_degraded`
  health event, and WHOSE regression it is, is decided before that row names anyone
  (`measures/trend_attribution.py`, F568): the same window is read across the fleet, and
  `scope` carries host · routine · unattributable — a host-wide condition degraded everything
  that ran on 2026-09-27/28 and filed three findings naming three routines for one problem with
  the box, so a `host` row now carries no `routine` at all and says what it is about.
  **Per-run cost** (`readmodels/costs/per_run.py`, D163) is the reading none of those give: what
  ONE run of a routine costs (`typical`), the compared windows behind the flag with their runs,
  and `trend` passed through verbatim so the profile can never disagree with the page. It adds no
  cost vocabulary — same `usage_runs` fold, same `volume`/`notional_cost`, same window pair — and
  **every window it serves is BOUNDED**: `typical` is a median over the routine's last
  `TYPICAL_WINDOW` (10) runs, served beside `typical_window` and `typical.runs` so a consumer can
  say how much history the figure rests on. An unbounded median answered for every release a
  routine ever had, and so carried forward whatever an old defect wrote; a bounded one leaves
  that behind as the routine runs, which is why the R3112 integrity vocabulary is gone from the
  payload rather than converged. Served by
  `GET /changes/{slug}/cost` (`web/fleet/api_changes.py`, beside that view's other per-routine
  read models) and read by the **Per-run cost** panel of a routine's development view
  (#/changes/<slug>, `static/views/changes/cost-panel.js`), which states the window beside the
  median rather than showing a figure whose span the reader cannot see.
  `POST /routines/{slug}/recipe/revert` is the one-click rollback (recipe files only — never
  `POST /routines/{slug}/recipe/revert` is the one-click rollback (recipe files only — never
  routine.yaml or state; queued while a run is active and applied when it ends, D78-A).
  Flag-first: the improver never auto-reverts.

## Child runs (spawn + subtask), questions, injection

- **There is ONE child-run concept**, defined once in `engine/children/child.py` (F338): an isolated run
  with its OWN directory, its OWN budget sliced from the parent's remainder, its own recipe or
  pattern, and a declared relationship to its parent. A parallel and a sequential `child` (the
  action's `mode` field, D241) and (F325) a conversation `branch` are three scheduling MODES of it
  — parallel, sequential, and forked-from-a-conversation — not three concepts, and they share this
  contract underneath. The mode was once carried by two kind NAMES, `spawn` and `subtask`, which
  is how one concept read as two mechanisms. Three names had invited
  three mental models, and the copy drifted between them until it claimed something false —
  that children share the parent's working directory (R409/R410). The contract is: isolation, a
  budget of its own, and a declared HAND-BACK (below). `engine/children/child.py` owns the mode
  vocabulary the prompt copy renders (`mode_noun`) and `runs/handback.py` the hand-back path (`dirname`),
  so the three surfaces — kind copy, observations, docs — cannot drift apart again.
  The in-engine modes are materialized from a workflow pattern and run recursively
  (`engine/children/build.py` `build_child`, tree on disk under `runs/<ts>/sub/<n>/`), differing only
  in SCHEDULING and budget. A child's fs roots EXTEND the
  parent's — the parent routine dir and every configured/granted root stay reachable from
  `sub/<n>` (F185; capabilities stay off, resources inherit). Both are NON-BLOCKING background
  threads — the turn loop never monopolizes on a child, so the conversation stays responsive.
  **spawn** = PARALLEL (≤4 parallel; you keep working). **subtask** = SEQUENTIAL (start it, then
  `wait n=N` before the next so you can fold its result in; `turns` pins its budget, else half the
  parent's remainder). **The HAND-BACK**: a child returns its finish summary always, and returns
  FILES by writing them into its OWN `artifacts/` — the convention the Artifacts panel and
  detached tasks already use, so no action-schema field was added and a non-child run pays
  nothing. The engine copies those into the parent's `artifacts/from-sub-<n>/`
  (`handback.collect`, the one copy every hand-back shares) and NAMES the landed paths in the
  notification, so a parent never greps the runs tree for a child's output. Collection happens in
  `subruns._collect`, the child's single finalization point — two paths report an exit (`wait`, which consumes finished
  children directly, and the turn-boundary announcement), so collecting in either reporter was a
  race. Isolation is kept on purpose: a shared writable dir between concurrent children is a race
  the engine would have to arbitrate, and an isolated dir plus a declared hand-back gives the same
  result with none. A child's completion is delivered by the turn-boundary hook
  (`announce_finished_subruns` — one `CHILD RUN FINISHED (<mode>)` headline for every mode); `wait` is RESPONSIVE
  (it yields the moment a user message is pending — `inbox.has_pending_messages` — so the loop drains
  it and the parent replies, then waits again). Children are threads, so they die with the process
  (DELIBERATE — the subprocess alternative was evaluated and rejected, docs/child-runs.md § Process
  model): a resume marks any still-running child aborted and notes it (`history.orphaned_children`),
  and a subtask does NOT survive a conversation reply-finish — a job that must outlive a reply is
  the separate **`detach`** capability below, not a subtask.
  Decomposition is recursive (a child hits its own decompose gate; depth ≤ `max_child_depth`) and
  the `general-task` seed workflow carries its gate as `separable(work)` — true when the work
  splits into independent chunks whose own context would crowd out the rest of the run, which
  routes it to a parallel `child` per chunk, and false keeps it inline (ordered steps that each depend on
  the previous are sequential `child` runs, the shape the task-specific patterns carry);
  `converse` handles decomposition as inline prose.
  Children are killed at parent finish (never outlive it); exits fold usage into the parent. The
  recursive tree is visualized live in the run/conversation rail (`rsched/readmodels/run_view/subruntree.py` →
  `static/components/rail/subrun-tree.js`). `child_start`/`child_end` events carry `mode` (sequential/parallel)
  + the child's allotted budget — payload EXTENSIONS, not new event types. Children running at an interruption are dead on resume — boot marks each aborted
  (`history.orphaned_children` → a synthesized `child_end`) and tells the model; finished-child
  results ARE replayed (announcements reconstituted from `child_end` events).
  Pattern per child: pick a library slug, or `workflow: "generate"` to draft one (gated — see below).
- **A detached background task (`detach`) is the CROSS-REPLY counterpart** — for a long fire-and-forget
  job (a 20-min scrape) that must OUTLIVE a conversation reply. Unlike a subtask/spawn thread (dies with
  the reply's process), it runs as its OWN daemon-managed `engine-run` under a NEW `background_home`
  (config peer to routines/conversations), `routine.yaml` carrying `owner: {slug, dir}`. The engine
  handler is tiny — reject unless a root conversation (depth 0, under `conversations_home`), else drop an
  intent in `background_home/.requests/`; the daemon's **`DetachedManager`** (`daemon/background/detached.py`, single
  writer of `background_home`, ticked from `scheduler.run_forever` after the cron loop + a boot reconcile)
  owns the lifecycle — materialize (`build.materialize_to_disk`) + `runner.fire` on a third
  `BACKGROUND_SLOTS` pool → poll `status.json` (the `EventBus` is lossy) → on terminal, DELIVER
  (idempotent via `delivered.json` + a deterministic msg filename): copy `artifacts/` → owner, write a
  durable `<owner>/inbox/` message, then WAKE (`runner.resume` if idle, else the live reply drains it)
  → rebuild `<owner>/state/background.json` → gc past a grace
  window. The **global pause (D34) is enforced PER PHASE inside `tick`**, which is also the boot
  path's gate (`_boot` reconciles before the tick loop's pause guard ever runs): the two phases that
  START a run — intake's `fire` and the wake's `resume_terminal` — are HELD, while deliver/digest/gc
  proceed because a finished task's hand-back starts nothing. Neither hold drops anything (the
  request file stays unconsumed; the wake is state-driven), so neither files a health event. F721:
  the tick sat OUTSIDE the `if not is_paused:` guard, so a paused instance kept starting runs —
  silently, and worse at boot.
  A detached run HOLDS the restart's quiet gap like any other active run: `start_new_session`
  changes the session, not the container and not the cgroup, so it survives the daemon's exit on
  neither deployment (Docker ends tini and the kernel SIGKILLs the PID namespace; the systemd
  unit's default `KillMode=control-group` kills the cgroup). The wait it costs is bounded by the
  task's own 60-minute budget, and a background task uses deferred asks only, so it can never park
  on a user and the gap always comes. Structural, not a permission: a root conversation gets it at
  setup and nothing else does; action = `detach`. Monitor/cancel via `web/conversations/background.py`
  (`GET/POST …/background`, `…/background/{id}/cancel`); the rail renders the jobs. See
  docs/background-tasks.md.
- **A SINGLE ACTION in the background (`background: true`, D118)** is the third and smallest unit,
  and the one that keeps the SAME context: not a child run and not a detached job, just one slow
  step the run should not sit through. `core/actionkinds.BACKGROUNDABLE_KINDS` — `util`, `script`,
  `shell`, `websearch`, `code_search`, `read_file`, `view_image`, `memory_read`, `read_rule`, each a read or
  a fetch whose only effect is its observation — may carry the flag.
  `route.dispatch_action` runs the kind's CALL-TIME GATE first and synchronously
  (`_gate_for_background` → the D39 secret gate for `util`/`script`, which a thread cannot run
  because it files a blocking ask and a thread has no turn to block on — F633), then hands the
  action to `engine/background/calls.py`, which runs the ordinary dispatch path for that kind in a daemon
  thread (`engine/background/calls.runner`: `scriptcall.do_script` for `script`, `executor.dispatch` otherwise —
  the same callable `route._route` runs behind the gate in the foreground)
  and returns a *started* observation (a handle,
  the kind, a note) at once, so the turn ends and the conversation keeps its speaking turn. The
  real observation is appended at a later turn boundary by `background.collect`, beside
  `archival.collect` and `announce_finished_subruns`; `closeout` calls `background.settle`, which
  records a result that landed too late (`unread`) or a call still running (`abandoned`, its
  in-flight model calls closed via `instrument.abandon_open_calls`) and names BOTH losses in the
  run's summary — in two deliberately different sentences, because the abandoned call's result is
  gone while the landed one's sits unread in the transcript and need only be read
  (`engine/background/wording.settle_note`; F715/D195, the hidden-pending-call case a run cannot
  flag for itself because it was never shown it). A run that read everything gets no line. A run that no longer wants a result CANCELS it — `kill handle=bg1` (D176 option (a):
  `n` stays the sub-workflow namespace, `handle` addresses a background call) routes to
  `background.cancel`, which drops the Pending from the live list AT ONCE, so `collect` cannot
  deliver it and the cap slot frees immediately. **What it stops depends on the kind.** For
  `background.STOPPABLE_KINDS` — `util`, `script`, `shell`, the three whose thread is blocked on a
  SUBPROCESS — it is a real kill: `Pending.stop` is set before the cancel records, the thread
  dispatches against `_cancellable_ctx` (a shallow `__getattr__` proxy carrying `background_stop`,
  which `control.cancelled_for_turn` prefers over its turn-keyed file channel), and
  `process.run_jailed` ends the command's whole process group through `procgroup.terminate`
  (F586/D160-C). A proxy and not a mutated context because the real one is shared with the live
  turn; a delegate and not a copy because transcript/meter/usage-lock IDENTITY carries the
  parked-spend booking (D167). For the reads — inside the interpreter, where
  Python has no interruption point — only the delivery stops and the call runs to its own end
  unread. Either way the spend books (D167), and `stopped_work` on both observations says which of
  the two happened; both promises are stated in the `handle` field's own schema description,
  because that is the only documentation a run meets at the moment it decides. A cancelled call is recorded with
  `cancelled: true` rather than `abandoned`, so a reader can tell a deliberate drop from a run
  that ran out of turns. All these records are `observation` events carrying
  `background`/`handle`/`started_turn` — payload EXTENSIONS, no new event types. The console
  turns all four endings into sentences in ONE module, `static/components/transcript/obs-background.js`
  (plus the `cancelled` row state in `static/styles/obs.css`), which is also where the `kill`
  confirmation chooses its namespace: `handle` when the action carried one, `n` otherwise — F723
  was that choice missing, rendering "sub-workflow #undefined terminated" for every cancel. Built on the ARCHIVAL shape, deliberately not on
  `DetachedManager`: a daemon-ticked multi-process unit would not start until the next tick, by
  which time the reply's process is gone. A CONTROL kind may not carry the flag, nor may any WRITE
  (a file, a memory note, a util or a rule): a later action could read state the deferred call
  had not written yet. Every refusal is given WITH THE REASON inside the schema-retry cycle.
  **Three things now share the word "background" and the distinction is
  load-bearing**: a within-reply `child` thread, a cross-reply `detach` task, and this
  per-action flag. Name the mechanism, never the adjective alone.
- **ask_user** is `blocking` (poll `inbox/answer-<qid>.json` up to `ask_timeout_min`, then the run
  CONTINUES on the action's stated `default` and the record stays open as deferred) or `deferred`
  (filed to `questions/pending/`, surfaced in a later run's state digest). It asks ONE question,
  or SEVERAL in one action via `questions:` — each entry carrying its own
  `question`/`options`/`default`/`request`/`config_patch`/`blocks_work`, filed as one decision
  record per question through the same single-question seam and sharing one `batch` id
  (`engine/asks/batch.py`; D212). A batch is never blocking: `mode: "blocking"` parks the run on ONE
  answer, which cannot mean anything for several, so `grammar` refuses the pair. Every record
  carries its CLASS — `blocking` or `closing` (`messages/askclass.py`), ORTHOGONAL to `mode`: the
  class says whether the asking run could do its work without the answer, `mode` whether its
  process sat and waited for one. The SUBJECT sets the default (a typed access `request` is
  blocking, a plain question closing) and the run overrides per question with `blocks_work: true`.
  The class's first READER is the finish: a run's own open closing asks ride its `finish` event as
  `closing_asks` (`engine/asks/closing.py` selects them — this run's qids only, nothing already
  answered, a pre-class record reading as `closing`) and the run page renders them on the finish
  banner with their options as buttons (`static/components/decisions/closing-asks.js`), posting through the
  ONE answer route. The surface follows the axis: a closing ask is read where the result is read,
  while the Decisions page carries what is actually holding work up. **An answer given there is
  REVISABLE** — the receipt keeps what was said and offers a *revise* button posting to the same
  `POST /api/questions/{qid}/revise` the Decisions page uses (`revise_question_answer`: a queued
  answer is rewritten, one a run already read is re-queued so the next run reads the amendment).
  Answering one of three closing asks and then wanting to extend it is the ordinary case, and
  until then this surface had the answer box and nothing after it, so an answer typed on the
  banner was final the moment it posted while the same answer on the Decisions page was not.
  **And the receipt survives a RELOAD**, which it did not at first: the payload is written once,
  at finish, and selects the run's own OPEN asks, so an ask answered afterwards is still on the
  banner as an ask — the receipt was reachable only through the answer form's success path, i.e.
  in the session that answered, and a reload offered a fresh answer box for a question already
  answered. The component now reconciles against the shared questions store at render, the way
  the transcript's inline forms already do, and renders the receipt for a row the server reports
  `answered` (still open until a run consumes it, carrying its `answer` —
  `readmodels/decisions/catalog._mark_answered`). It acts on that POSITIVE fact only: absence from the
  open list is not read as settled, because acting on a negative would take the answer box away
  from an ask that is merely outside a scoped read.
  An ask may carry
  `request: "<entity-id>"` — a typed ACCESS REQUEST (entities.py; docs/rules-permissions.md's
  grant model): the record then settles ONLY on one of the typed allow/deny × now/forever
  decisions (plus *allow once* for the once-grantable classes, `entities.ONCE_CLASSES`: a
  turn-action class is spent by the next dispatched matching action (D65), a secret or an fs
  root by the next action that RECEIVES it (D76), then revoked; the Decisions page's buttons;
  free text is held, D38),
  forever-decisions are applied
  to routine.yaml by the WEB at click time (`permissions/grants_apply.py` — the engine never writes
  config), and every decision seeds the run's in-memory overlay (`engine/asks/grantoverlay.py`) at
  whichever seam consumes it: the blocking answer, boot (decided between runs), or the live
  turn boundary (a deferred ask answered mid-run — the running run's policy, schema and util
  sandbox pick the grant up at once). The run view's **ask back** is the one reply to a
  blocking decision that decides nothing — on ANY of them: a plain question, a util, rule or
  curated-reminder approval, an access request, the secret-exposure request. It ends the wait
  at once (a plain non-settling reply is held instead, D38) and reaches the run on the
  observation of the action that asked, in one wording (`observations.asks.dialog_reply`): the
  operator's words, and the instruction to answer them and re-submit that action. Nothing is
  written, granted or run on it. The record stays open, and the re-submission SUPERSEDES it as
  the next decision filed for the same SUBJECT (`protocol.handle_ask`; `loop.dialog_qids` keyed
  `(type, subject)` — the util, the rule, the reminder id, a request's entity ids); no
  unrelated ask can resolve it. The key outlives the leg: a resumed leg — a restart between the
  ask-back and the re-submission, a conversation whose next reply re-submits — re-keys every
  record still open from the transcript (`dialog.rebuild_dialogs`; the `question` event carries
  the subject), across replies as well, because an open decision outlives the reply it began in. Blocking asks are durable records too, and the console is
  the ONLY surface that carries them: no channel mirrors a decision, and the engine and daemon
  make no implicit outbound send at all (0.230.0 — see docs/notifications.md). Browser push is
  the away-from-console tier, rendering the same open-decisions record. The web layer posts
  answers into `inbox/`. Decisions-page LIFECYCLE (fields on the one record shape, never a new
  type): a blocking ask can be **deferred to the next run** (a `{defer: true}` inbox marker —
  the engine unblocks on the stated default, the record stays open; stale markers are swept at
  boot), a non-blocking one **snoozed** (`snoozed_until` on the record → `snoozed: true` derived
  on read; hidden from the inbox + badge, still in the run's digest), and a routine with >5
  unanswered deferred asks gets a `decision_backlog` flag on its dashboard card.
  Any of them can also be **DECLINED** — the page's first-class "no"
  (`POST /api/questions/{qid}/decline`, `web/questions/answering.py`). R2197: answering closed
  an item only by saying something, a snooze left it open in every run's digest and a defer
  released a parked run without deciding, so a refusal could only be prose. A decline writes the
  ORDINARY answer payload (`rsched/messages/decline.py` owns the one payload shape, the one phrase and
  the digest line), so the item leaves the open set exactly as an answer does and
  `collect_deferred_answers` drains it unchanged — what it adds is the VALUE
  `decision: "declined"` (+ an optional `reason`), carried onto the answer pair both delivery
  seams read, so the asking routine matches a token instead of parsing a sentence. An ACCESS
  REQUEST is refused by the route (400): its "no" is `deny_now`/`deny_forever` — the values the
  engine reads to deny the grant and the only ones that settle a blocking request's wait
  (`engine/asks/replies.held_not_settled`) — and the question-scoped word is kept separate from
  that grant vocabulary for exactly that reason.
  **A decision can also be rendered through A2UI** (D310), the open protocol for agent-declared
  UI: `GET /api/questions/{qid}/a2ui` (`web/questions/a2ui.py`) composes the SAME record as a v1.0
  `createSurface` envelope, so the console's own surface and
  one a routine streams are indistinguishable to the renderer. The renderer is vanilla ES modules
  under `static/a2ui/` — `surface.js` the protocol state (envelope dispatch, JSON-Pointer binding,
  collection scopes), `expr.js` the regex dialect and `formatString`'s grammar, `functions.js`
  the Basic Catalog's fourteen functions, `render.js` the walk and catalog resolution,
  `widgets-layout.js` + `widgets-input.js` the eighteen components — with NO bundler and no
  `node_modules`, which is what keeps the browser gate driving files served straight from
  `static/`. Catalogs are MIXABLE and resolve per component via `@catalogId`, and a component
  that resolves to NO catalog is refused rather than falling back to the only one registered,
  which the spec forbids. Registered: the Basic Catalog, and the ANSWER-HOST catalog
  (`static/a2ui/widgets-answer.js` — `HostSlot`, `ConsoleRow`, `ActionButton`, `CodeText`,
  `HintText`, `ConsoleStack`, `ConsoleText`, `CodeBlock`), which is what proves mixing end to
  end. Its `ActionButton` carries a ROLE vocabulary rather than class-shaped variants (b13): a
  surface says what a control MEANS — `commit` the one act of its band, `choice` one of several
  equivalent picks, `alternate` an act beside the commit, `dismiss` backing out — with a
  `density` of `regular` or `compact`, and the catalog decides the class. A role and a density
  COMPOSE, so no name is ever added for a combination of looks, which is what the four names it
  replaced had already started doing; an unknown role, or a control whose role no surface stated,
  is refused in place rather than painted as a default. The answer-host catalog is the HOST's
  own and is deliberately never served to a model: `HostSlot` mounts a node the console owns, so
  a surface an agent streamed could reach into the console's DOM by naming it. This instance's
  AGENT-facing catalog (`static/a2ui/scheduler-catalog.json` — a run-transcript block, a diff
  view, a gate-verdict panel, which the protocol has no equivalent for) is DECLARED and
  schema-checked but still registered by no renderer, so a surface naming one of its three
  components is refused: that extension remains staged work, not a capability to build on.
  **The console's own ask surfaces render through A2UI too** (D321): `components/decisions/answer-form.js`
  — the ONE answer form every ask surface builds on — no longer builds DOM, it DECLARES its
  controls as a surface (`components/decisions/answer-surface.js` composes the `createSurface` envelope in
  the browser, since every host already holds the record and a page of decisions must not fetch
  an envelope per card) and the protocol's renderer draws it. Its returned
  `{node, input, submit, setSettled}` contract is unchanged, so its six hosts were untouched;
  the typed field stays a node the FORM owns, mounted through `HostSlot`, because the renderer
  repaints a whole surface on every write to the data model and that element's identity is what
  the hosts hold (the arrow-key order, the draft key, the caret). The one-answer-in-flight lock
  travels as data (`/sending`), so every control that could start a second answer is drawn
  disabled by one write rather than by a loop over buttons.
  The SETTLED RECEIPT and the CONFIG PROPOSAL render through it too (D321 step 2):
  `views/decisions/settled-card.js` declares its body through `views/decisions/settled-surface.js`, and
  `components/decisions/config-proposal.js` its band through `components/decisions/proposal-surface.js`. Each surface
  composes its OWN envelope and reuses the host catalog as vocabulary — `answerSurface()` is not
  extended, because a composer serving four surfaces becomes a switch over which one is asking.
  Both keep their external contract, so no host file was edited; both lend the nodes whose
  IDENTITY is a contract back through `HostSlot` (the receipt's revision box carries
  `class="answer-input"` and `data-persist="revise-<qid>"`, which a drawn `TextField` could not,
  since the renderer repaints a whole surface on every write); and both leave what makes them
  trustworthy in the host — the revision POST, and the proposal's PATCH together with the
  honesty gate that verifies every key against the endpoint's own `updated` list (R102). The
  gestures are agent events the host routes, so there is still one writer of an answer, of a
  revision and of a config change. A part that must be swapped after mount (the receipt becoming
  its revision editor) is a `deleteSurface` plus a fresh `createSurface`, because the host
  catalog has no conditional visibility on purpose: a `ChildList` expresses repetition, not
  "show this part".
  Of D321's five named surfaces, three needed no work of their own:
  `components/decisions/closing-asks.js` and `static/views/conversations/page.js` render through A2UI
  TRANSITIVELY, by importing `answerForm` and `questionPanel` from the converted form. The point of adopting it is element types the console's cards do not
  have — a filterable chip picker instead of a row of buttons, a validated long-text field, the
  without-an-answer sentence in a modal — and the ANSWER still travels one route: every gesture
  is an A2UI agent event the console card's HOST routes (`components/decisions/answer-surface.js` — the
  surface posts nothing) to `POST /api/questions/{qid}/answer`, so `answerfile.write` remains the
  only writer of the inbox's answer shape. **One rendering per decision** (D325): a comparison
  rendering once folded under each card; now that the cards render through A2UI themselves it
  would show the operator the same decision twice, so it is gone. The AGENT-facing surface is
  the ROUTE, `GET /api/questions/{qid}/a2ui`, whose envelope `web/questions/a2ui.py` composes —
  no console module stands between an agent and it.
  `~/routines/.control/reports.jsonl` is the append-only REPORT ledger every routine writes
  through the ungated `report` action (`R<n>` id, routine, title, detail, an optional `target`
  when the reporter can name the owner, plus event rows folded onto it: `delivered`, stamped
  when an addressed target's run drains the message, and `retracted`, appended when the user
  withdraws a not-yet-consumed delivery — the outbox's one write, docs/messages.md).
  Unaddressed rows are self-audit's triage queue; addressed
  ones are also delivered into the target's inbox for its next scheduled run — no run is
  started. The Messages page reads it, so a hand-off that carried is distinguishable from one that
  silently never arrived (docs/items.md).
  `~/routines/.control/hooks.jsonl` is the one HOOK store (`rsched/hooks`, D152): a report, a
  consequence reminder, a mid-run injection and a finding or decision are configurations of one
  five-field record — trigger (`send` · `match` · `moment` · `schedule`), addressee (`routine:<slug>` ·
  `run:<id>` · `child:<label>` · `parent` · `operator` · `triage` · `self`), payload, delivery
  (`next_prompt` · `turn_boundary` · `hold_before_action` · `decisions_page`) and disposition.
  Two rules fall out and bound what a hook can do: the run tree is the only addressing scheme,
  and `hold_before_action` is the only delivery moment that can change what runs. For a REPORT
  this stream is now the SOURCE on BOTH sides, which is what "replace last" meant:
  `ledger.file_report` writes the hook first and appends the `reports.jsonl` row as its
  PROJECTION (`rsched/messages/reports/ledger.py`), lifecycle events included, and a hook that cannot be
  written refuses the filing — while `ledger.read_reports`, the one seam ~20 modules read
  through, folds the STREAM (`rsched/messages/reports/ledger.py`, step 9). No caller changed; what the
  step cost was the HISTORY, which had to be complete first: a one-shot pre-stream backfill,
  then a repair of 8 mirror-era rows whose hooks carried no disposal at all.
  The stream is the read's ONLY source: a read never opens `reports.jsonl`, and the memo
  fingerprint covers the stream alone. (Until the comparison was retired every cache miss also
  folded the ledger and served it when it named a report the stream lacked; the two had held
  exactly the same report rows for weeks, so that cost ~21 MB of parsing per miss to find them
  equal.) `reports.jsonl` stays WRITTEN for its readers outside the engine (the operator's own
  eye, routine scripts that fold it); its bytes are unchanged.
  An ITEM — a finding or a decision — is a source on both sides the same way (F945,
  `rsched/items/records.py`): the daemon's watch over self-audit's `report.json` writes the hook
  first and `.control/item-records.json` is folded from the stream, with `hook_of_record` the
  exact inverse that carried the pre-stream history over and keeps the round trip a checked
  claim. Two row shapes keep the stream readable whole: an `entry` row only for a row that is
  NEW or CHANGED, plus one compact `observed` row per read naming the ids the report held —
  which is also where a departure comes from, since a row leaving is a fact about the report
  that omitted it rather than about the row. An item is addressed to its OWNER, so findings,
  decisions and reports fold by recipient through one reading. The reminder layer and the
  injection path still own their stores and MIRROR their writes here (`engine/reminders/write.py`,
  `engine/loop/feeds.inject_user_message` through `engine/reminders/mirror.py`), best-effort — including
  the target's disposition of a foreign hook, which is a later row about the same id. A
  reminder's DEFINITION is read from the stream alone (`reminders/liveset.py`), joined with the
  tally only `state/reminders.json` carries; a reminder the store names and the stream does not
  is not served.
  The FIFTH source is the `schedule` trigger's first user, which is what closed the campaign's
  last gap: a ONE-SHOT is a `schedule`-triggered hook (`rsched/scheduling/scheduleproj.py`, D152 gap 5),
  armed from the routine page or by a routine's own `schedule_run` action, with its ending —
  `fired` · `cancelled` · `skipped` — as a later row about the same id. The request spool
  (`.control/schedule-once/`) stays the SOURCE here, unlike a report: the daemon fires from the
  spool and consuming the request file IS the non-repeating guarantee, so the hook row is
  best-effort and can never stop a one-shot being armed. What it adds is the answer to "what
  will fire LATER", which no store could give across mechanisms — `scheduleproj.request_of_hook`
  is the exact inverse, so the projection is testable rather than asserted.
  The stream's own two readings are finally SERVED: `readmodels/hook_activity.py` folds it once
  (memoized on its stat fingerprint) into `next_fires` — the one-shots still armed, soonest
  first, each with its target routine, instant, reason and who armed it — and `deliveries` — the
  injection and run-tree rows, newest first, with the channel rendered in words
  (`engine/channels.user_authored` deciding person from machine) and a run-tree row's
  `disposition: open` read as "not delivered — the write failed", which is the only record of
  that failure anywhere. A THIRD reading answers for the stream as a whole: `whole_stream` folds
  EVERY row by whom it concerns (`readmodels/hook_recipients`), per recipient the row count, the per-source
  breakdown and the newest stamp, with `covered` reported beside the stream's `total` so a
  source nothing knows how to attribute shows up as a gap rather than as silence — the two lists
  above are windows on two of six sources, and F945's "one stream, one page" asks the page that
  carries them to read all of it. `GET /api/hook-activity` serves all three to the MESSAGES
  page's hook-activity panel (`static/views/messages/hook-activity.js`), which is where the panel
  lives since the ledger it sits above is itself the stream's majority; operator-only like the
  other fleet reads. The
  PENDING fold comes first and `due_before` orders what is left: over raw rows it would list
  every fired one-shot as overdue, since an ending is a later row and not a change to the arming
  one — and a pending row whose instant has passed is shown as such, never dropped, because it is
  a one-shot the daemon has not consumed yet.
  The REPLACE for this source is DONE, which ends the campaign's *wrap first, replace last* for
  the schedule hooks: the dashboard week strip (`/api/schedule/week`) answered "what fires next"
  per routine from the spool, and now reads `next_fires` instead. `rsched/readmodels/one_shots.py`
  holds both readings and the switch: the stream decides, and the spool is a FLOOR under it —
  a request the spool holds and the fold cannot see is served anyway and filed, so no reading of
  that route can lose an armed fire. The comparison is by REQUEST ID, the identity both stores
  share, and either direction files `hook_stream_diverged`: the spool ahead means an arming row
  never landed (best-effort by design, which is why the floor exists); the stream ahead means a
  terminal row never landed, and that fire IS now drawn — visibly, with its id filed, which the
  design order chose over suppressing it. An unreadable stream degrades to the spool's own
  answer rather than to an empty strip, and FIRING is untouched: the daemon consumes the request
  file, and that consumption is the non-repeating guarantee a fold cannot give.
  The switch was staged behind *a week of the parity check reading clean*, and that week ran
  with no divergence filed — but with almost nothing armed in it either (the stream holds one
  arming row in its whole history), so what the switch rests on is the floor above, not the
  measurement.
  The FOURTH source is the one the store was built for: a RUN-TREE hook (`engine/children/runtree.py`,
  F695), which is the `report` action with `target: "parent"` or `"child:<label>"` and has no
  store of its own — delivered on the `hook` channel at the addressee's next turn boundary, with
  no `R<n>` because both runs are gone in minutes and an item nobody can close is exactly the
  backlog pathology the ledger exists to show. It is what the lifted `ctx.depth > 0` return in
  `feeds.drain_injections` opened: a child drains its own hooks, and nothing else. Two
  writers are deliberate for now: the report ledger and the reminders store have readers
  outside this engine (the Decisions page, self-audit's folds, the per-routine fire tallies),
  and the duplication ends when the surfaces ride the one mechanism.
  The two DECISIONS taken from report history — the open-thread cap that refuses a run's
  fourth parallel report to one owner, on the write path, and the pre-finish hold that asks a
  run to answer a hand-off before it ends — read the same folded stream as every surface
  (`threads.open_threads` / `still_owed` over `ledger.read_reports`), so a refusal or a
  hold is always justified by the count a person can see. `hook_of_row` (`tests/helpers.py`) keeps
  the projection's exact inverse, which is what makes "the ledger is a projection" checkable
  row for row. Every finished
  (sub)run appends to
  `~/routines/.control/workflow-usage.jsonl` — the routine-improver routine's evidence stream
  for the shared library it owns — its `library-pass` stage reads this stream each sweep —
  AND the durable spend series (tokens + cost + uncensored-referral count per finished run; run
  dirs fall to retention, this stream survives): `readmodels/stats/spend.monthly_spend`
  aggregates it per routine × month — the Stats tab's "Monthly spend" table and the dashboard cards' compact month line
  (bg-task slugs attributed to their owner conversation; depth-0 entries only, a parent already
  folds its children in). Records carry payload EXTENSIONS (never a new shape): `recipe_commit`
  (health-by-recipe-version outlives retention), `utils` (per-util outcome counts — ok / error /
  usage_error (exit 2 = bad args) / missing / denied / rejected, counted in `RunContext.count_util`
  at the executor + validation seams; a denied call never becomes a turn, so it is counted where
  it is raised; a call the run's abort ended is not counted at all; subrun records carry their
  OWN counts, never folded into the parent), and
  `asks_deferred` (deferred-question churn). `readmodels/stats/util_calls.py` joins the stream with the library's
  git history (created/revised per util) and a stat-memoized transcript backfill for pre-stream
  runs — the Stats tab's "Global utils" table, computed live per request. Its PERSISTED snapshot
  (`util_calls.snapshot_path()`, read only by the `util-stats` util) has ONE writer: the daemon's
  `daemon/watches/util_stats_snapshot.py`, debounced on `run_*` bus events, in a thread. Every engine used to
  write it at its own run end, paying all three source reads per run for a file no engine reads. The referral AUDIT (`ctx.referrals`: turns + llm
  calls the uncensored
  model answered — both paths increment it, children fold into the parent, status.json carries it
  per run) surfaces on the routine page's Models section.

## Conversations (interactive sessions)

A **conversation** is a routine-shaped dir under its OWN home (`conversations_home`, default
`~/conversations`): schedule-less, `kind: conversation`, and — unlike routines — **never
git-versioned** (no `.git`, so the engine autocommit no-ops; delete means gone). The user's first
message IS `instruction.md` (or, when a **playbook** is picked at creation, the playbook's brief
seeds it and the first message specializes it — see Libraries & seeds → Playbooks); the `converse`
library workflow is materialized in verbatim at creation (no LLM in the path — `conversations.py`;
title + editable tags arrive off-path via the system model). **Finish-per-reply**: every reply ends in an authored finish whose summary IS the
chat message; the next user message resumes the SAME run in place (fresh budget window — turns,
wall clock, tokens and subruns all reset — and fresh once-only guards, since each reply is a new
task; a reply interrupted and resumed keeps its own, `engine/loop/guardscope.py`). A new conversation
has NO per-reply ceiling (`conversations.CONVERSATION_BUDGETS`, all -1; a person can set one) and
the routines' `standard` deliberation: what ends a reply is the work reaching a handover point
(a finished plan step, a verified deliverable, a decision for the user, a blocker), and what the
user asked for is kept as GOALS (`engine/goals/goals.py`) that a reply declaring itself `final` must
meet. A conversation's spine is its own **working plan**
(`state/plan.md`, written and revised by the run, inlined at the top of every later reply by
`state_digest`) — the emergent counterpart to a routine's compiled `stages/` + `phase.json`.
- Runner: conversation replies draw from a **reserved interactive slot pool** (`INTERACTIVE_SLOTS`,
  3) — cron can't queue a chat reply and vice versa; `engine_cmd` targets `cfg.dir` (a path),
  which `_routine_dir` accepts, and names the config + homes the child must resolve to (F394). Run resolution in `web/runs/lookup.py`/`web/questions` is home-aware.
- **Slash commands**: the user can run the SAME effect actions/utils the model can, from the chat
  input (`/util …`, `/read_file …`, … — autocomplete + a reference panel fed by
  `GET …/commands`). A command-flagged inbox message EXECUTES at the turn boundary via
  `feeds.run_user_command` — parse (`engine/actions/commands.py`) → the model action's exact
  validate_action gates → the model's own routing table (`route.dispatch_action`, so a
  `/util` passes the D39 secret-exposure gate exactly as the model's call does) — costing NO
  model turn; the observation lands in the
  transcript (`user_injection {command}` + `observation {user_command}` payload extensions) and in
  the model's context as one USER COMMAND message. **The speaker turn stays with the user**: when
  the model has handed the turn back (an authored finish) and the resuming message ONLY runs
  commands (`loop.leg_commands` and not `leg_prose`, boot sets `leg_after_authored`), the loop's
  command-only gate ends the leg after boot with NO model turn and NO reply
  (`closeout.exit_commands_only` — no finish event, result.md untouched, status→finished); the next
  PROSE message hands the turn over and the model replies, seeing the command results replayed. A
  run with its OWN work (a scheduled routine fire, crash recovery mid-workflow) has no authored
  hand-back, so it always proceeds and a command there is injected context. Loop-control kinds are
  not commands.
- **Branching** (`rsched/runs/branches.py` + `web/conversations/branches.py`, F325) — the `branch` MODE of the
  child-run contract (`engine/children/child.py`). `fork_conversation` copies a conversation at a chosen TURN
  into a new dir: the parent's routine.yaml config wholesale plus a `parent: {slug, turn, forked}`
  record, `main.md`/`instruction.md`/`tuning.yaml`, `state/` and `attachments/` (the files the
  inherited history refers to — a transcript naming a missing attachment is a broken history), and
  the transcript up to the fork point. NOT `artifacts/`: the branch produces its own and hands those
  back, so copying the parent's would make every hand-back return the parent its own files. The cut
  snaps to a clean turn boundary via `rewind.cut_index_for_turn`, the SAME cut the D69 rewind uses —
  a prefix ending mid-turn would replay as an assistant action with no result. Per-event `usage` is
  STRIPPED from the copy (the parent accounted for that spend; counting it again in the branch would
  double it instance-wide) and the header is rewritten to name the branch, since every read model
  keys off it. A terminal `status.json` beside the copied transcript is what makes a branch an
  ORDINARY continued conversation: the user's first message in it goes down `resume_terminal` and
  replays the inherited history, so the engine has no branch case at all. Because it is a copy, a
  branch **cannot mutate the original**.
  **A branch of a branch records its WHOLE lineage** (E3.7(b)) — `lineage: [{slug, turn}, …]`,
  oldest first, in both `routine.yaml` and the transcript header, beside the immediate
  `branched_from`. The reason is `rewind._leg_start`, which bounds a reply at the LATEST
  `finish` or fork cut before it: a turn-indexed fork can land MID-REPLY, so the inherited
  reply it cut has no finish of its own, and with only the immediate fork recorded an
  inherited reply lying before that cut found no bound at all — it read as the conversation's
  FIRST, so flagging it (⚑) would have discarded the entire inherited history and re-sent
  `instruction.md` in place of the message that really opened it. A conversation forked before
  `lineage` existed keeps working on its single `branched_from` cut (`rewind._fork_turns` reads
  both). The sibling worry about child NUMBERING needed no fix and is pinned instead: a branch
  copies no `runs/` (`branches.COPIED_TREES` is `state` and `attachments`), and
  `build.claim_child` numbers from the highest child directory ON DISK rather than from the
  transcript, so an inherited `child_start` event can never collide with a real child.
  **Merging is deliberately a HAND-BACK, not a transcript merge** — two divergent histories cannot
  be interleaved into one coherent conversation. `hand_back` copies the branch's `artifacts/` into
  the parent's `artifacts/from-branch-<slug>/` and files ONE inbox message on the `branch` via —
  a LIVE via that the parent's next reply drains, and deliberately NOT a USER via, so nothing wakes
  the parent for it, the composer never offers it as the operator's own editable text, and it does
  not advance `ctx.user_replies`. The copy, the directory name and the wording are
  `runs/handback.py`'s, shared with a subtask's and a detached task's hand-back
  (`dirname` / `collect` / `text`): three landing places
  (`from-sub-<n>`, `from-branch-<slug>`, `from-bg-<id>`), one copy, one wording, each naming the
  landed paths rather than a count. The same delivery shape as a detached background task
  (`daemon/background/delivery.deliver`),
  which is the point — a hand-back is the child-run result and the parent already knows how to read
  one. It does not wake the parent; its next reply drains the message. Both ends are explicit user
  actions (`POST …/branch`, `POST …/handback`, with `GET …/lineage` for the family in both
  directions): where two lines of work diverge, and whether a branch's result is worth the parent's
  attention, are decisions that cannot be inferred.
- **A rewind restores a conversation's FILES too** (`runs/artifact_snapshots.py`). A routine's directory
  is the git repo `autocommit` writes at every run end, so its deliverables have a history and a
  run can be undone from it; a conversation is not versioned, and `artifacts/` holds exactly what
  the newest reply left there. So a rewind put the transcript back and left the files as the
  discarded replies wrote them — the conversation saying one thing and its deliverables another.
  Each reply's close-out now copies `artifacts/` to `.artifact-snapshots/<run-ts>-t<turn>/`
  (`artifact_snapshots.take`, called from `closeout.finish_run` for conversations only, best-effort so a lost
  undo point can never fail a reply), and `rewind.rewind_transcript` restores the newest snapshot
  at or before the turn it kept (`artifact_snapshots.restore`), reporting it as the result's `artifacts` key
  — ABSENT when no snapshot covered that turn, so "nothing to put back" cannot read as a restore.
  A copy rather than a diff, because the moment that matters is the one where the automation is
  wrong and a person can act on a copied file with no tool at all; what was live is copied aside
  as `pre-restore-…` first; the store keeps `artifact_snapshots.KEEP` snapshots per conversation and never
  prunes a pre-restore copy. The directory is dotted, so the conversation page's artifact listing
  never serves a snapshot as a deliverable.
- **UNDO A RUN** (⤺ on the run page, `runs/undo.py` behind `web/runs/finished.py`) — the
  VERSIONED half of the same order, for a routine rather than a conversation: a routine's dir IS
  a git repo, so the material to undo is the run's own autocommit rather than a snapshot. Three
  bounds, each load-bearing. It reverts the run's deliverables and recipe and **never `state/`**
  — that is what the NEXT run reads, so reverting it would make the next run repeat the work or
  act on a world that no longer exists (git reverts whole commits, so the protected paths are
  restored from `HEAD` after the revert rather than excluded from it). It is **REFUSED when a
  later commit touched the same paths**, naming them, because a revert that silently drops
  someone else's later edit is worse than no undo — and a routine repo has several writers (its
  runs, `routine-improver`, the operator by hand). And a **resumed** run is several commits, one
  per leg (`<run id>: ok`, or `… recipe revision (ok)` — the only place a run's identity reaches
  its repo), so all of them are reverted newest-first; undoing one leg would leave a state nobody
  can reason about. It REVERTS rather than rewrites: the run's work stays in the history, the
  undo is itself a commit and itself undoable, and nothing already pushed needs a force-update.
  The GET half is what makes the control honest — the page asks what an undo WOULD do before
  offering the button, so a refusal arrives as a sentence a person can act on rather than a grey
  button.
- **Refusal flag** (⚑, `web/conversations/refusal_flag.py`, operator decision 2026-10-01) — any reply of a
  settled conversation can be REDONE on its uncensored model, which then carries the conversation.
  One POST, validated whole before its first write: the reply and everything after it go through
  the D69 truncation (`rewind.rewind_transcript(before_reply=(turn, ts))` — the cut lands just
  before the message that OPENED the reply, `rewind.reply_opening`: what the user sent between the
  leg's start and its first turn, a first reply's message being instruction.md, so its cut keeps
  the header alone; the tail is archived and result.md set back to the last reply kept),
  `models.main` becomes the uncensored model (a pick, when there is none, lands as uncensored AND
  main) through `config_fields.validate_models`, and the message is re-sent verbatim on the
  `conversation` via carrying `refusal_flag` inbox metadata, which the engine records as the
  `operator` seam's `refusal` event as it delivers the message (`refusal.record_operator_flag`
  from `feeds.inject_user_message`) — the transcript keeps one writer. A reply is addressed by
  its turn AND its finish's `ts`, because one that ran no turn of its own (a classifier refusal
  that exhausted the chain) shares the previous reply's turn number. A GET on the same path is the
  warning gate's preview, so the browser never re-derives which message opened a reply. The one
  path on which the uncensored model answers and acts; since the 2026-10-16 takeover order the automatic path does too - a refused request is handed to the routine's uncensored model whole, with the exponential back-off (docs/endpoints.md).
- Web: `web/conversations/` — `create.py`, `messages.py`, `pages.py` and their siblings
  (create/message are multipart — **attachments** land in
  `<conv>/attachments/` and ride the message text as an `[attached files]` block; vision util for
  images, `read_file`'s Markdown conversion for a PDF or an Office document). The same upload
  path serves a ROUTINE: the run page's injection (`web/runs/messages`) and a routine-page queued
  inbox message (`routines/messages`, D275) are multipart too, saved by the one saver
  (`web/files/attachments.save_attachments`) into the ROUTINE dir's `attachments/` — the run's
  own working dir, so the recorded rels resolve for `read_file`/`view_image` — and served back
  by `routines/files` `/attachment` (that dir and nothing else) for the Messages panel.
  **Artifacts**:
  deliverables the model `write_file`s into a DELIVERABLE DIR —
  `artifacts/`, `reports/` or `output/` (`web/files/artifacts.py` `ARTIFACT_DIRS`, one list governing
  listing, serving and deletion; R339/F336 — scanning `artifacts/` alone left the panel empty for
  a run that committed a verified `reports/*.pdf`, with no way to register it) — are listed/served
  here and rendered in the chat's side panel (html sandboxed, md/img/pdf/csv/json
  inline); routines get the SAME panel on the run view (`routines/files` `/artifacts` + `/artifact`,
  `components/files/artifacts.js` with `base: "routines"`), with the phase-graph card on top.
  A file fetched for the panel or the files card is a blob URL, and a blob URL carries the
  console's ORIGIN — so a new tab opens one as itself only when its type cannot carry script
  (raster image, audio, video, PDF, plain text, an untyped download) and frames everything else
  in the same `allow-scripts` sandbox (`components/files/blob-tab.js`): a page a routine wrote never
  runs with the operator token in reach.
  The RAIL those cards sit in is one component too (`components/rail/rail.js`, R341): the run view
  and the conversation view render the same collapsible sections, remembered per browser —
  they were divergent copies, and only the conversation one could collapse (F296/R340).
  WHICH sections the run rail has is `views/run/rail.js` — artifacts, files, phases,
  children, goal, plus two added LAZILY only for a run that has one: `oversight`
  (`views/run/ladder-strip.js`) and `jobs` (`views/run/job.js`, F646 — which of the
  routine's jobs this run is working on, is owed, or checkpointed; docs/jobs.md).
  UI: `static/views/conversations/page.js` + `views/conversations/chat.js` (work folded per reply,
  `[new-topic]` first-line marker → warn + one-click fork) + `components/files/artifacts.js`.
  **Refer-to** (messenger reply analog, run view + chat): every rendered message carries a
  hover ↩ that primes the composer; the send prepends ONE leading quoted line
  (`> re <label>: <snippet>` — `transcript.js` `splitRef`/`referButton` own the convention)
  to the message TEXT, so the model reads it as plain markdown — no new event field, and
  renderers show it as a quote chip. Slash commands never take a reference (the `/<kind>`
  head must lead).
  **Row controls** (F217, run view + chat): beside that ↩, every transcript ROW carries ⧉ copy
  and 🐞 report-as-bug (`components/transcript/row-tools.js`, which owns the one clipboard call site —
  `copyBtn` moved there out of `chat.js`, since a transcript row cannot import from a module
  that imports it). The ADDRESS comes from the mount: `views/run/page.js` passes `runId` (and `sub`
  for a sub-run's own transcript), without which a row names only its routine and a turn number
  — ambiguous across runs, and a sub's turns read as the parent's. ⧉ copies what the row SAYS —
  its address (run, sub-run, turn, kind), the
  narration, the brief and the result, read off the row at click time because the observation
  lands an event later than the action. 🐞 opens a pre-filled, editable message and queues it to
  the routine that owns the run through `POST /api/routines/{slug}/messages` — the operator's own
  inbox channel (`routines/messages.create_message`), read at that routine's next run. There is NO
  report-filing route and this did not add one: a `report` is a RUN's utterance and a person's is
  a message (docs/messages.md), so the control files the message a person would have written. No
  routine on the mount (a conversation's work fold) means no inbox to reach, so the 🐞 is absent
  rather than broken.
  **A `view_image` row** (R3357) shows the FILE under the action and the ANSWER in the result
  (`components/transcript/obs-image.js`): the path and its thumbnail ride the `.act` element, because which
  file was opened is part of what was DONE — visible without expanding the fold, where F559's
  thumbnails used to sit, and reading `paths` as well as `path`, which rendered an empty brief
  for a batch. The result cell is bounded by what the engine records, and says WHICH path
  produced what it shows: the `vision` util's returned description IS the answer where that
  fallback ran (`via: "vision-util"` + `text`), while an image shown DIRECTLY to a multimodal
  model has its reading in the model's NEXT turn and nowhere in the observation — so the row
  says so and points at that turn (`data-turn-link`, landed by `components/transcript/turn-link.js`) instead
  of inventing prose nobody read off the image. That pointer rides the TURN, beside the rule-fire
  strip and NOT inside the result's `<details>`: a fold starts collapsed, so a line appended
  there is invisible until the reader expands it — the very defect F559 moved the thumbnails out
  of, and `to_have_count(1)` passes on an element nobody can see
  (`test_the_answer_pointer_is_visible_without_expanding_anything`). Showing the reading IN the row would need the
  engine to record it against the `view_image` observation; that is not built.
- **Playbooks** (see Libraries & seeds → Playbooks): the new-conversation form has a playbook
  picker (`GET /api/playbooks`); the composer carries **Save as playbook** (`POST …/playbook` →
  distil a new one) and, when the conversation was seeded from a playbook, **Update playbook**
  (`PUT …/playbook` → revise that one) — both distil from the transcript via the `system_model`.
- Defaults: routine default permissions+capabilities, the `detach` action (structural for a root
  conversation, since a finished task reports back into the chat), tuning.yaml
  `deliberation: deliberate` (chat is judgment-heavy; slider in the header panel), the `shell` action OFF (one-click grant;
  `scheduling` greyed — routine-only); rules = the routine defaults minus decision-record, plus **git-checkpoint**
  (checkpoint commits in external project repos — the conversation dir itself is unversioned).
  Conversations feed workflow-usage + health events; they are EXCLUDED from the dashboard,
  scheduler, and instance-export. `seed_sync.sync_seed_library_docs` (every boot) lands new seed
  workflows/rules/permissions/patterns + playbooks (subfolder-aware), skipping anything the
  library's git history shows was deleted — how `converse`/`git-checkpoint` and seed playbooks
  reach existing instances without un-deleting what an operator removed.

## Libraries & seeds

ONE git-backed library repo (`libraries_home`, default `~/.local/share/routine-scheduler-libraries`),
seedable from the repo and syncable to a remote, holding **workflows/** (control-flow patterns),
**rules/** (the general rules — ONE copy each, held by slug), **permissions/** (conduct
docs whose `requires:` frontmatter names the capabilities they presume), **playbooks/** (reusable
one-shot conversation briefs — the save/use-instruction analog), and **utils/** (the ONLY way
routines run code, with the `gu` dispatcher at the root). Repo seeds: `library-seed/` (workflows +
rules + permissions + playbooks),
`util-seed/` (utils, plus `gu` itself). **The dispatcher is tracked** (`util-seed/gu`, D225): it is
what every `util` action ultimately invokes and the reader of a util's `net:`/`secrets:` header —
the declarations that decide which network access and which credentials fold into its sandbox — so
it is repo code with a test suite (`tests/test_dispatcher_seed.py`) and the release gate, not an
unversioned file beside the library. `utils/library.py` `ensure_library` installs it on a fresh library
and never overwrites an existing dispatcher. There is NO routine seed: a meta routine is authored like any other
routine, through the scaffold path, and a fresh instance starts with none — the dashboard shows
a notice while every meta routine it does have is disabled. `self-audit`
works LOOKUP-FIRST from `.codemap/` — a compact derived map of this repo (module API surface,
routes + JS callers, contract literals, mechanical audit flags — orphan candidates
pre-verified by a whole-repo reference scan) the library code-search util's `map` verb regenerates at orient
(gitignored; delete-and-rebuild, never hand-edited; `--since` prints the symbol-level change
set for the since-anchor review). Its companions: `sym` (syntax-aware surgery — read one
complete symbol with a content hash, compare-and-swap replace with a whole-file re-parse
gate, `diff` as a scoped per-symbol old→new review with signature-impact notes, `check` as
a syntax pre-gate before pytest). `token-lab` is
the token-efficiency R&D loop: measures real usage, tests methods via llm subcalls ONLY (never
integrates), publishes `artifacts/report.html`. The **library-sync** ROUTINE
(0.165.0; it was a daemon job from 0.29.0 and is a routine again — the two git operations were
never the work, noticing and REPORTING that a push stopped landing is, and a job whose only
outcome surface was a status file let 94 commits pile up unpushed)
syncs the WHOLE instance into that one repo: each routine's working tree (minus `runs/`, `.git`,
transient inbox/question state and whatever the routine's own `.gitignore` keeps out) into
`routines/<slug>/` and the server config — every `*token`/`*api_key`/`*secret`/`*password` value
AND the password of any URL redacted — into `config/`; then commit (`add -A` over the whole
tree, under the shared repo lock) → pull --rebase --autostash → push (never over a failed pull).
**No file reaches that repo carrying a credential the instance holds**, wherever a routine keeps
it (`rsched export` live, seeded as `util-seed/utils/instance-export`). Before writing anything
the export reads every credential stored beside the config — the config's own, the central and
routine-scoped Secrets stores, the OAuth connections — and every routine's webhook tokens. A
routine.yaml has its webhook tokens redacted; any other file containing one of those values,
verbatim or JSON-escaped, is WITHHELD: never written, pruned from the tree if an earlier export
put it there, and reported by NAME, never value — with `was_mirrored` when the credential has
therefore already left the machine and is the operator's to rotate. library-sync reports each
withheld file to the routine that keeps it, which owns the fix. Withholding rather than redacting
is deliberate: every file the mirror holds stays a byte-identical copy while a credential kept in
a routine's tree (a copy of the config in its state, a token pasted into a script) stays visible
as the defect it is instead of shipping doctored. A Secrets-store value counts when its name or
JSON-map field says credential (`*KEY`, `*TOKEN`, `*SECRET`, `*PASS`/`*PASSWORD`/`*PWD`, `*HASH`,
`*API`, `*AUTH`, `*CREDENTIAL(S)`) or spans lines — never when it is a path: the store also
keeps addresses, hosts and user names that sit in hundreds of routine files by design. A value
under 8 characters (the engine's redaction floor) is not matched. The export fails CLOSED — a
config or store it cannot read refuses the whole export, since it cannot vouch for a mirror whose
credentials it cannot see. **One store it cannot read any more is the point of
`GET /api/credential-names`** (D171, operator decision 2026-10-08): the sandbox hides the whole
config dir from every util and every shell by design and Landlock only subtracts, so from
2026-10-03 the export could not read `secrets.env` at all and the off-box mirror went stale
rather than shipping unvouched. The daemon is unsandboxed and already reads the stores, so it
serves the NAMES — the central store's (already in every run's prompt, D46), the routine-scoped
ones as one UNATTRIBUTED union (D103 keeps whose they are inside the daemon), the OAuth store's
credential-bearing field names and the config's credential keys — and never a value: the response
is identical on an instance holding real credentials and one holding placeholders
(`web/system/credentials.py`, deliberately NOT under `/api/settings`, which the routine token
the export runs under is refused wholesale). A by-NAME scrub list cannot do everything a
by-VALUE one did — it cannot recognise a central-store credential someone pasted into an
unrelated file — so a redactor using it must say which sources it could still scan by value,
never let a shrinking `withheld` list read as a clean one. **That gap is what
`GET /api/credential-screen` closes** (D296, operator decision 2026-11-19, option a): names
cannot be matched against content, so the export has been exiting 0 having compared nothing by
value for the central store and the OAuth connections. The MATCHING moves to where the values
already are. A caller names absolute paths; the daemon opens each one itself — `O_NOFOLLOW` plus
a regular-file check on the open descriptor, inside the instance's own homes (`routines_home`,
`conversations_home`, `background_home`, `libraries_home`), containment judged on the RESOLVED
path — streams it under a 64 MiB bound (deliberately ABOVE the export's own 10 MiB exclusion,
since those files are precisely the ones nothing ever compared) with a `longest needle − 1`
overlap so a credential straddling a read boundary is still found, and answers with the NAMES
the match is stored under, the coverage of the comparison, and the **sha256 of the exact bytes
screened** — which binds the verdict to those bytes, so a caller can prove it publishes the file
that was screened. `clean` is said ONLY on full coverage, a whole file read, nothing matched and
nothing changed under the read (`st_dev`/`st_ino`/`st_size`/`st_mtime_ns` re-checked after); a
truncated read, a changed file, an unreadable source or an unopenable path is `unknown` and
never "absent" — a discovery failure read as confirmed absence is how a mirror prunes a file
nobody screened. It is a GET, because a screen reads: acting on the verdict (withholding,
pruning, refusing to push) stays the export's, so `ROUTINE_TOKEN_MUTATIONS` stays empty. D171's
isolation is NOT loosened — no value appears in any response field. The residual channel is
stated rather than papered over: since needles are whole stored values of at least 8 characters,
a caller who already knows a value in full can have its presence in a file confirmed; no prefix
and no shorter fragment ever matches, and no caller-supplied bytes are screened at all
(`redaction/needles.py` builds the needle set from each store's OWNING module, `redaction/filescreen.py` does
the rooted bounded scan, `web/system/credentials.py` serves it). `library/seed_sync.py` tops the
library up from the seed at every boot. Everything in the library is user-EDITABLE from
the Library tab, and DELETABLE except permission docs (the capability layer's conduct surface) and
the `converse` workflow (every conversation is materialized from it BY SLUG, so losing it
breaks conversation creation) — both guards are server-side.
A deletion STICKS, for every kind. The boot sync (`sync_seed_library_docs`, and `sync_seed_utils`
before it) tops the live library up with anything the seed carries and it lacks — but it asks
`libgit.path_was_deleted` first, so a doc the operator removed in the Library tab is not brought
back at the next restart and pushed. (It used to be: only utils had that guard, so a deleted seed
workflow or rule returned at every boot.) The sync covers the flat kinds — workflows, rules,
permissions, settings PATTERNS and the reminder store's README — plus whole playbook folders. It is ADD-ONLY and stays that way: these
files are user-editable, so overwriting one would discard an operator's edit silently. A seed doc
or util whose TEXT must change on a live instance is carried by a one-shot migration instead,
which replaces the live copy only while it is byte-identical to the seed it supersedes and names
every copy it left. (The worked example, the `converse` pattern's goals revision, was carried
that way on 2026-10-08 and its one-shot deleted on 2026-11-12 when its marker came due; a fresh
install gets the revision from the seed sync itself.) Add-only is right for PROSE and
insufficient for the frontmatter keys the ENGINE reads by name — a permission's `requires:`, a
rule's `assists:`, a pattern's declarations are a contract with the engine rather than the
operator's text, so one file with one owner and one sync policy leaves the engine unable to
update its own half. That gap is now measured rather than assumed: `seed_declarations.py` reads
both copies of every live doc at boot and files `seed_declarations_stale` naming each doc and key
whose declaration diverges (`stale`) or is missing from the live copy, changing nothing. An
`extra` live declaration is not a divergence — the per-entry sync and the operator may both add
one legitimately — and an entry list differing only in ORDER is not either, since every entry is
a candidate evaluated by id. On this instance the first measured answer was ZERO.
- **Workflows** are self-contained **Python pattern files** (`.py`) that DEPICT a routine's control flow —
  never executed, parsed statically with `ast` (`library/pyworkflow.py`). Each has a `META = {...}` dict
  (`slug / name / description / when_to_use / version / tags / includes`, optional `tools:`
  allowlist), a `PHASES` literal, a top-level `main()` whose body is the per-run control flow,
  one function per step, and dummy parameter imports (`from routine.params import …`) naming the routine's
  parameters by type+meaning. The runtime is
  unchanged — routines are still the markdown `main.md`+`stages/` the orchestrator interprets: `decompose.decompose`
  turns a Python pattern into that markdown at scaffold; `materialize` renders it whole (sub-routines/fallback).
  A `tools:` list restricts action kinds (`finish` always allowed), and must COVER the pattern's
  action-import line — the schema is narrowed to `tools:`, so an imported-but-excluded kind is prose
  for a channel the run cannot emit. **An EMPTY list is a restriction, not an absent one** (D242):
  `tools: []` means the always-kinds and nothing else, while NO `tools:` key means every kind.
  `construct.configure` tests `allowed_tools is not None` for that reason — under the falsy test it
  shipped with, `[]` read as "unrestricted" and a workflow asking for nothing got the whole surface. A pattern's `DONE_WHEN` literal is the skeleton of what one finished
  run leaves behind, which decomposition turns into the routine's own `## Done when`; whether a ROUTINE
  ever finishes is its operator's finish line, never a pattern's. A CONTRACT NAMES ONLY THE TASK
  (`library/taskcontract.py`, docs/authoring.md): no pattern imports a ledger helper or has a
  record step, and no DONE_WHEN line names the run's own record — the engine keeps that record,
  so `routine.state` offers only `phase`, the cross-run lifecycle value set at a milestone. The same
  vocabulary refuses a generated recipe that asks its run for bookkeeping and fails `rsched
  validate` over a live one. `lint/workflows.py` gates every change;
  `generate` drafts via the `system_model`. Routine creation is initiated from a CONVERSATION ONLY (D58/D59) — there is no standalone new-routine
  wizard page. The conversation agent clarifies the task WITH the user in normal chat, then emits the **`create_routine`**
  action (`engine/actions/create_routine/handler.py`) — valid ONLY from a root conversation — which materializes the routine
  SYNCHRONOUSLY through the SAME `authoring.scaffold` path an accepted proposal takes (decompose the chosen
  workflow into main.md + stages/, record its held rules, write routine.yaml, init the auto-push git repo; the
  daemon's `registry_rescan_s` timer picks the new dir up).
  **A created routine is born with a resolvable `uncensored` role** (R3680,
  `authoring/uncensored_default.py`): every settings pattern ships `models: {}` as boilerplate, so a
  routine created outside a pattern — or from one whose `models` block nobody filled — had no refusal
  target at all, and `endpoints.for_uncensored` returning None meant the engine could not re-drive a
  refused turn (it advanced the catalog fallback chain into more censored models and then ended the
  run). `scaffold` therefore FILLS the role when nothing named it, from what this instance already
  stands for rather than from a hardcoded name: the most common `models.uncensored` across the
  existing routines, kept only if the catalog still serves it (a stale name would reproduce F643),
  else the catalog's SOLE model whose name or provider id says it has no guardrails. Neither → the
  role is left unset, exactly as before. A role someone CHOSE is never overwritten. Once the operator
  names a fleet default (`system_uncensored_model`, Settings → Models) the fill writes nothing: the
  engine resolves an unset role to that default and the blank picker says so, so a later change of
  the default reaches every routine that names none. There is no clarification ROUTINE behind
  any of this: the standalone clarification wizard was retired with D59; the clarifying now
  happens in the conversation's own chat.
  The intake is held to a WALKED clarification, and the walking is done in DECISIONS (F383): every point
  still open goes to the user as its own `ask_user` carrying `options`, which the console renders as
  numbered picks — prose in the reply makes the user compose an answer the agent already knew how to
  offer. What cannot be a gate is whether the answers are REAL: a machine check cannot tell a settled
  answer from a plausible one, and the cause of a thin intake is the generation copy, not a missing
  validator. Three answers must be SETTLED before a draft is presented as decided: what the routine
  PRODUCES each run (the artefact by name and where it lands), what DONE looks like for ONE run, and which
  pattern it is built on — that last one chosen from a catalog that always ends in `generate`, drafting a
  NEW pattern fitted to this task, so the workflow question is never a closed list — and that catalog
  EXCLUDES harness patterns (`meta`, e.g. `converse`), which assume a present reader a scheduled routine
  never has. The `create_routine` kind surface states the three as a precondition with a checkable test
  (could you QUOTE the user's own answer? if not, ask rather than draft), and the draft observation tells
  the relay to name any of the three that is still the agent's inference rather than present it as the
  user's decision. That observation ALSO carries `design_checks` — the operator's standing intake rules
  (SHAPE: offer the ingest/outbound split into two routines in one lane · MECHANISM: mark the
  judgment-free repeated steps for the routine's own `scripts/` · OWNERSHIP: the instruction is the
  TASK, conduct is rules and capability is permissions · SCOPE: schedule/budgets/workdir/models are
  config, never the instruction). This is the ONE live copy of the intake contract. A second copy
  lived in a `clarify-instruction` pattern that nothing ever executed, so it went stale unnoticed
  — it still described conduct as per-routine "traits" long after rules became one shared library
  doc. It was deleted with its content lifted here.
  **A run without a user in the loop QUEUES instead of creating** (F328, `rsched/messages/pending.py` +
  `web/pending/proposals.py`). The restriction to conversations was right — a scheduled run has nobody to
  design WITH — but its consequence was wrong: routine-improver reached a run holding a fully
  designed, user-approved routine plus the lane it belonged in and could not materialize either,
  so the design was hand-carried back to the operator to paste in (R353). The missing piece was
  never permission, it was a QUEUE. Both kinds are now surfaced to every run and the HANDLER
  decides: a root conversation materializes through D92's preview→confirm as before — whose
  confirm gate asks whether the USER has spoken since the draft, not whether the engine PROCESS
  changed: a later leg answers that by existing, and a blocking `ask_user` answered inside the
  drafting leg answers it too, which the older pid-only test read as silence and charged the user a
  second, content-free "go" after they had already said yes (R1310, `RunContext.user_replies`);
  anywhere else
  the same call writes a proposal to `.control/pending-creations/<id>.json` and returns an
  observation saying plainly that nothing was created and not to re-issue it. Before it is
  written, every field of it drawn from a FIXED vocabulary is judged against the LIVE one
  (`pendingvocab.py`, D229/F610): the workflow pattern against the library on disk, a lane's
  members against the registry, `on_failure` against `lanes.ON_FAILURE`, a cron against the same
  croniter call `lanes.create` makes, the slug's shape against `ids.is_slug`. An invalid value is
  refused in the observation the FILING run reads, naming the field and the vocabulary — the
  `config_bridge` discipline, for the same reason: the accept is whole-record, so a bad field
  arrived as a 4xx on the operator's click, "three different fields in one day", and the run that
  could have fixed it had finished days earlier. Only a value the accept would refuse is refused
  here, so a filing check can never be stricter than the apply. The Decisions page
  carries a band of proposals — what would be created, from which routine and run, with the full
  instruction — and one click materializes through the SAME `authoring.scaffold` / `rsched.fleet.lanes`
  calls, or discards. **The engine still never writes `routine.yaml`**: the web layer materializes,
  exactly as it applies forever-grants, and that is why the materializer lives there. The proposing
  routine learns the outcome the ordinary way, from an inbox message its NEXT run drains — nothing
  is woken, because a creation is not urgent and a queue that started runs would be a scheduler in
  disguise. Ungated like `report`: a proposal nobody approved creates nothing and reaches nobody but
  the operator's own page, so the approval IS the gate and it is a human. `manage_lane`'s `list`
  still answers directly (it writes nothing — a run that cannot read the lane store cannot
  propose a correct change to it); every mutating verb queues. A within-reply CHILD is still
  refused outright at every depth > 0 and the kinds are not even surfaced to it — a sub-workflow
  must not create routines or reshape lanes as a side effect, since a proposal from one traces
  back to nothing the user reasoned about. The queue is for a run that HAS a user, just not now.
- **Rules** (`library-seed/rules/`, `# rule:` heading, NO requires — lint-enforced): GENERAL
  rules — principle prose a run applies to its own case. ONE copy each, in the library: a routine
  holds SLUGS (`routine.yaml` `rules:`), named in the state digest with the moment each applies
  (`rules.when_lines`, from each rule's own `effect:`) and read on demand with `read_rule`, so revising the
  library text reaches every holder at its next run with no migration and no fork to drift. Nothing
  is copied into a routine dir and no LLM adapts anything at creation — a rule is general by
  construction, so the decompose pipeline only receives the held slugs as an index.
  The SET a new routine starts with comes from its PATTERN (`META.includes`, falling back to
  `DEFAULT_RULES`), not from a judgement made at creation: nothing has read the recipe yet,
  because the recipe is what creation is about to write. Judging a routine's setup is the
  recommender's job (`settings/recommend.py`, *Recommend for this routine* on the routine page),
  once there is a recipe to judge — and it proposes rather than flips: its answer is a set of
  pending changes, each with its reason, that the user keeps or drops before one accept (D108). The set is changed afterwards ONLY by the user (`rules.py`, `POST /{routines,conversations}/{slug}/rules` — one
  shared impl, which the conversation header uses; the routine page's rules panel rides that page's
  one accept instead, which waits for an active run like every routine config edit): the config
  list is the state, the tail is DERIVED and rebuilt from it. The rules endpoint is deliberately
  not 409-guarded — no run writes routine.yaml, so the web layer is the sole writer; through it a
  newly bound rule even reaches a LIVE run via control.json `add_rules` → `engine/switches.apply_rule_additions` (an
  engine note read from the library, since the prompt is immutable), and an unbind does too, via
  `drop_rules` → `engine/switches.apply_rule_drop` (a note that the rule no longer binds; its
  assists stop with it).
  The TEXT is a separate ownership: `read_rule` is UNGATED (a routine must be able to read what
  binds it, and library prose has no side effect; reading one it does not hold applies for that run
  only) and takes a catalog SLUG, never a path — the name is joined onto the library dir, so a
  path there once read any `.md` on the host past the run's fs jail — while `write_rule` is gated by the **rule-authoring** permission under its own approval
  dial `rule_confirm` — a revision lands on every holder, which is not the decision write_util's
  `confirm` governs. There is deliberately no `remove_rule`: deleting a rule silently un-binds every
  holder with nothing to catch it, so a run reports it and the user deletes it.
  The routine defaults (`DEFAULT_RULES`): `evidence-discipline / ask-policy / fix-the-cause /
  problem-routing / decision-record / web-research / outcome-first` — the conduct every kind of
  work meets;
  conversations drop decision-record and add `git-checkpoint` (external-repo undo points). The
  rules of a KIND of work are bound by its settings pattern. The shipped inventory of 18 rules is
  the table in docs/rules-permissions.md; where each came from is docs/curated-rules.md.
  Holding a rule IS its on/off switch — an unheld rule contributes nothing — and
  docs/curated-rules.md records each one's provenance, its evidence strength, and the candidates
  REJECTED on evidence (self-critique, anti-sycophancy prose, numeric confidence) so the set grows
  on observed failures rather than folklore. The **rules-review** meta routine owns the layer: it
  reads how runs actually interpreted each rule and revises the shared text from that evidence.
  The five **after-run improvement passes** (bugfix / research / features / UI / efficiency) are NOT
  rules — the **routine-improver** meta routine owns them and sweeps every routine (honoring
  `improve: false`). `DEFAULT_RULES` (config) is the no-LLM fallback selection.
- **Permissions** (`library-seed/permissions/`, `# permission:` heading + machine-read
  `requires:` — the capability keys a doc may presume, no approval dial among them): CONDUCT docs
  of the two-layer permission set. The routine's enforced surface is its own routine.yaml
  `capabilities:` — `actions`, `utils` (an entry is `name` or `name:verb`), the dials
  `confirm` / `rule_confirm` / `remind_confirm` / `config_confirm`, and the
  levels `runs` /
  `reminders` (the full
  key list with each one's meaning is docs/rules-permissions.md, not restated here) —
  grantpolicy.py builds the run policy from it alone, so a doc-without-capability config fails closed;
  a doc's `requires:` names what its instructions presume and drives the UI's activation cascade
  (activating a doc switches its requirements on; on the ability cards a required capability has
  no switch of its own — the doc is the switch — and the server runs the SAME raise-then-floor on
  every path that persists a mapping: save AND
  creation (scaffold, conversation create, the composer's ⚙ payload, the /defaults preview), so a
  mapping never expresses a capability its held docs don't require — from birth, not first edit).
  Both layers user-changeable ONLY; routines can't self-grant. The shipped doc set is 17 files
  in `library-seed/permissions/`, tabled with what each requires in docs/rules-permissions.md —
  ONE list, there. `util-authoring` is the default; the rest arrive with a settings pattern or a
  click. Reservable utils and verbs = the union of all docs' `requires.utils` (library-defined);
  gateable kinds = GATED_KINDS (engine-defined); `runs`, `reminders` and the approval dials are
  SETTINGS, never required by a doc. Permission bodies are SHORT (≤14 lines reach the prompt's CAPABILITIES section
  when held); the Library tab's permission editor has a prefilled, authoritative `requires:` panel.
  Any future permission-ish lever becomes a capability + a `requires:` entry, not a new yaml key.
  See docs/rules-permissions.md. `DEFAULT_PERMISSIONS`/`DEFAULT_CAPABILITIES` (config) are what a
  routine with no list or mapping of its own means; one that holds its own takes on a later
  default as a pending change, never a boot-time write. Historical data migrations are NOT kept:
  each runs once on the production instance and is deleted after convergence — a pre-0.8
  backup converts by booting the matching older tag first. MACHINE-CHECKED: migration code
  must carry a `MIGRATION(expires=YYYY-MM-DD)` marker comment; `tests/test_policy.py` fails
  once the date passes (and on migration-shaped code, or a back-compat alias table, without a
  marker). The grammar and the one reader behind all of it are `rsched.core.migration_markers`, where
  a marker counts as a DECLARATION only when it opens its sentence — narration about one is
  prose, after a tombstone comment quoting its own marker reddened `main` and blocked every
  release on the host (R2596). It also WARNS — never
  fails — for every marker inside `MIGRATION_WARN_DAYS` (21 days, F628), naming the file, the date
  and the days left: the hard fail is correct enforcement but a binary signal arriving on the
  morning it is already too late, in front of whoever happens to ship that day rather than whoever
  wrote the migration. Six markers in four modules once came due on one single date. Because a
  warning on a passing test reaches nobody, `daemon/watches/migration_deadlines` files the same window into the
  health stream once a day — `migration_due_soon` / `migration_expired`, both on the blocked-work
  surface, so a deadline is visible without running a gate (F702).
- **Playbooks** (`library-seed/playbooks/<slug>/`, `MAIN.md` + optional on-demand detail files):
  reusable, generalized **conversation briefs** — the in-app analog of the save-instruction /
  use-instruction pattern. A playbook is NOT a workflow (the `converse` workflow stays the harness);
  it only varies the *instruction*. `MAIN.md` front matter is `slug/title/when/tags/axis/updated`
  (`when` = the one-line catalog entry; `axis` = the generalization axis — what varies vs. stays
  fixed); the body is `## Parameters` (with `{{named}}` placeholders) + `## Instructions` + optional
  `## Detailed references` / `## Notes`. Storage + the live catalog are `playbooks.py` (a dedicated
  subfolder reader — NOT the single-file `library/docs.py`); git is the library ROOT
  (`libgit.commit(…, paths=["playbooks/<slug>"])`, C1.10). A conversation is SEEDED from a picked playbook (its brief
  becomes `instruction.md`, the first message specializes it, `playbook: {slug, commit}` in
  `routine.yaml` records the binding → `cfg.playbook_slug`). The conversation's **Save as playbook**
  distils a NEW one and **Update playbook** revises the bound one, both from the transcript via the
  `system_model` (`authoring/playbook_distill.py` — `PLAYBOOK_SCHEMA`, mirroring `authoring/decompose.py` and
  the same refuse-to-degrade discipline). `lint/documents.py` `lint_playbook_text` gates edits; the Library
  tab has a Playbooks section (`web/library/playbooks.py`). Reaches existing instances at boot via
  `seed_sync.sync_seed_library_docs` (subfolder-aware). See docs/playbooks.md.
- **Utils** are self-contained PEP 723 scripts: a docstring header (`<name> — summary`, `usage:`,
  `calls:` (sibling utils exec'd via `gu` — drives transitive secret/net resolution), `tags:`,
  `secrets: NAME,…`, `net: outbound|none`, `fs: roots|none|rw <path>|ro <path>`,
  `ingests: web|mail|chat|news|docs` (optional — its output carries content from OUTSIDE, which
  arms the provenance hold on the run's next outbound action, `rsched/utils/ingests.py`),
  `informational-exits: 2` (optional — a documented non-zero exit that is an ANSWER, not a failure:
  the declared codes stop counting toward the repeat-failure detector that fires `fix-the-cause`,
  every other non-zero still counts. `engine/observations/outcome.py`, F711; a routine's own `scripts/` helper
  declares it the same way) — the docstring is the ONLY machine-read surface;
  comment-form declarations above it are invisible), and a `--selftest` the engine runs before
  saving. `write_util` is gated twice: `headercheck.header_problems` rejects a missing `tags:`/`net:`
  line or a credential env var the code reads but `secrets:` doesn't declare (the Settings page can
  only prompt for declared secrets), then the selftest; approval rides the routine's write_util
  `confirm:` capability level. The selftest runs on the candidate OUT of the live path
  (`utils_stage.write_selftested`, F584/D161 — the one transaction both authors share): the
  script is staged in the library under a throwaway `staging--<name>-<pid>-<token>` slug and
  `utils/<name>` is written only on green, so no routine's `gu <name>` can reach an untested
  script while the selftest runs, and no failure path needs a rollback. Staged INSIDE the
  library because a selftest may call `gu` siblings and its declared secrets/net/fs/verb scope
  are read from its own header at that library; hidden from `list_utils` and `gu list`, and
  the prefix is refused as a util name. A header rejection is reported AS one — its own observation head
  naming each violated line — never as a selftest failure (R93), and a failed selftest surfaces
  exit code + both streams head+tail so the traceback's end survives. EDIT MODE (`anchor`/
  `replacement` instead of `content`) patches an existing util's source engine-side — a surgical
  fix never re-emits the whole script (`util name=show --full` returns the complete source) — and
  rides the same approval + staged-selftest gates. The selftest runner prewarms a net:outbound
  util's PEP 723 deps before the timed run (`run_util` prewarms net:none/undeclared ones itself,
  R40/R20), so a heavy dependency tree never spends the selftest timeout on toolchain install.
  A slug with a DELETION in the library's git history is a user
  decision: `write_util` on it is rejected inside the schema-retry cycle until the user allows the
  `recreate:<slug>` access request this run (`authoring.recreate_denial` / `utils/library.py` `was_deleted`;
  no allow-forever — a fresh deletion outranks any old grant), and the boot
  seed-sync never resurrects a deleted seed util. Discover with the `util` action `name: list`.
- **Every util subprocess is SANDBOXED** (docs/sandboxing.md): `utils_run.run_util` takes a
  `SandboxPolicy` and wraps the command in a Landlock jail (`rsched/sandbox/sandbox.py` policy +
  `rsched/sandbox/landlock.py` ctypes binding/child wrapper, verified working inside the production Docker
  container) whose visible filesystem derives from the run — routine dir + fs roots rw/ro, plus the
  toolchain (uv + caches — including a C compiler, F341: a util's PEP 723 deps are BUILT at call
  time, so a package shipped only as an sdist needs `build-essential` present in the image or the
  util fails at its first run — the library, system trees; the daemon-user HOME stays invisible: secrets
  store, ~/.credentials, ~/.ssh — with ONE deliberate rw carve-out: ~/.claude + ~/.claude.json, the
  claude CLI's session/credential store, so `gu claude` works under the jail). Network is the util's `net:` declaration (undeclared = no TCP;
  transitive over `calls:`). Server config `sandbox: strict|permissive|off` (default permissive:
  jail when the kernel can, warn and proceed bare when it can't; strict refuses instead; the child
  wrapper itself never degrades — it exits 97).
- **Secrets** are one central, write-only KEY→VALUE store (one `KEY=VALUE` line each;
  a value with newlines — an SSH private key — is JSON-quoted onto its line, so PEMs round-trip); a util subprocess receives ONLY the vars
  it (or a `calls:` sibling) declares — undeclared store keys are scrubbed even from inherited
  daemon env, in every sandbox mode. Endpoints and the subscription read the store as before; the
  UI flags unset declared vars.

## Ownership, concurrency, restart (daemon/)

- The **engine subprocess** owns `runs/<ts>/*`, `status.json` (atomic, single writer), and git commits in
  its routine dir. The web's own routine-file editor (`web/routines/files.py`,
  `PUT /api/routines/{slug}/file`) edits the RECIPE and the routine's own notes and REFUSES
  `routine.yaml`, `state/finish-line.json`, `.memory/INDEX.md`, `.git/`, `runs/`, `inbox/` and
  `questions/` by name, each refusal naming the endpoint or
  owner that holds the file (`routines/files.NOT_EDITABLE_HERE`); the shared config-field validators (models with the
  window-fit refusal, connections, machines, folder roots, tags) are `settings/config_fields.py`,
  called by both the routine and the conversation PATCH, whose request models (budgets and the
  schedule patch among them) are `settings/patchmodels.py`.
  The **daemon** writes `inbox/` plus the closeout of orphaned runs, retention
  (delete/gzip old run dirs), detached-task delivery (artifacts + `state/background.json` on the
  owner), and the `.control/` spools/ledgers. The **web layer** edits routine config only when no
  run is active (409 otherwise) — deliberate live-edit exceptions: conversation settings and rule
  bind/unbind through the rules endpoint (control.json `add_rules` / `drop_rules` tell the live
  run; the conversation header uses it, the routine page's one accept does not); web-side routine-dir commits take the
  engine's per-repo commit lock. The routine page's accept keeps that 409 (it writes three
  owners at once, so half of it is neither the old settings nor the new) but no longer DROPS the
  attempt: it is held as one record per routine carrying the active run's expected end — its
  start plus `max_wall_clock_min` — the settings page renders it as waiting and says when it can
  land (in the banner's own `role="status"`, never the error toast: a held accept is a state and
  not a failure, F761), and at run end a background drain replays it through the accept endpoint itself or
  EXPIRES it because one of its fields was decided elsewhere meanwhile (D178/F668,
  `pending_accepts.py`, `web/routines/held_accepts.py` and the replay in `web/routines/drains.py`).
- The daemon (`scheduler.py` + `runner.py`) fires cron through **`rsched/scheduling/firetimes.py`** — croniter
  underneath, and the ONE place a fire instant is computed: the fire table and
  the week view read it, so the strip draws what fires. It adds the rule croniter lacks (Vixie
  cron's): a cron whose minute and hour fields are both fixed names WALL-CLOCK times and fires
  once when daylight saving ends repeats the hour; a wildcard minute or hour is an INTERVAL and
  fires through both passes. The daemon spawns one `engine-run` subprocess
  per routine (never two of the same at once) under `max_concurrent_runs`; a run that blocks on a user
  question **releases its slot** (a PAUSED run too). **One place decides what refuses a fire and
  names it** — `Runner.fire_blocker`, the shape `resume_blocker` already had: `fire` consults it
  and so does the console's Run-now route, so a refusal can never be reported with a cause that is
  not the real one (it told the operator "already has an active run" whatever had actually
  happened). Its causes are `disabled`, `draining`, `overrun` and — F643 — **`stale_role`: a
  routine whose `models.main` names a model the catalog no longer serves is refused BEFORE a run
  dir is claimed.** `rolechecks.roles_problem` is the predicate, shared with `rsched validate`,
  the config write edge and the ROUTINE PAGE's problem panel (`rolechecks.config_problems` — the
  catalog question the loader cannot ask, because it cannot see the catalog; only the CHAT roles
  are judged, since `decision`/`decision_media` resolve against the decision catalog) — but the fire guard asks it only about `FIRE_BLOCKING_ROLES`
  (`main` today),
  **deliberately narrower than what `validate` reports**: the loop resolves `main` on turn one, so
  a stale name there means the run cannot reach its first turn, while `tool_call` and `uncensored`
  resolve only if the run makes such a call (`uncensored` only when a refusal is referred).
  `folder-reorg` carried a stale `uncensored` for weeks while every one of its runs finished fine;
  a fire guard over all roles would have taken a working routine dark to prevent a death that was
  not happening — a refusal must not cost more than the failure it prevents.
  **A name that resolves is not yet a chain that can fail over** (R2196, `rsched/config/rolechecks.py`,
  reported by `rsched validate`). `roles_problem` asks whether the catalog still carries the name;
  `chain_problems` asks the next question, offline and with no network call: does the role's chain have
  a reachable fallback at all, and do its members sit in more than one FAILURE DOMAIN? A domain
  has two independent axes, and sharing either one is fatal — the endpoint's `base_url` (one host,
  one outage) and its `key_var` (one credential, one expiry). The second axis is what happened on
  2026-09-14: `Astra high`'s only fallback was `Opus high`, both transported by `cliproxy`, so the
  chain read like a failover and was not one, and eight routines died at turn 0 within two minutes
  on a single expired subscription token. 0.344.0 then made resolution transitive so "the
  reachable set finally matches what a reader of `config.yaml` would already assume" — this is the
  same gap measured one layer out, over the instance rather than the code. The walk mirrors
  `resolve_chain`'s (breadth-first, declaration order, skipping self-references, duplicates and
  unresolvable names) but over NAMES alone, so it needs no registry and survives a broken config
  rather than raising on it. Unlike `stale_role` it blocks nothing and fails no command: whether a
  single-domain chain is acceptable depends on how many providers this instance has, so it is a
  `NOTE  failover ·` line and the operator decides. The failure it ends: `library-sync` and `tv-show-tracker-seedbox-manager` each
  carried a bare `Sonnet` stored when that was a catalog name, and after the rename each run died
  on its first turn resolving it (`EndpointError`, rc=1, no finish, no summary, an `orphaned_run`
  and nothing saying why). A run that cannot reach its first turn is now never born, and the
  refusal is recorded as `fire_refused` for EVERY fire reason — unlike an overrun or a drain, which
  are normal outside the cron path and recorded for it alone. **The spawn is an explicit contract, not an
  inheritance** (F394): the child is a fresh interpreter that gets none of the parent's
  configuration, so `engine_process.engine_cmd` passes `--config <the config the daemon loaded>` and
  `--homes <registry.homes_fingerprint>`, and `engine-run` — which defaults NEITHER — refuses the
  run when the named config resolves to different homes. Without that, a caller holding a config
  it built rather than loaded (every test) spawned an engine that read `~/.config/routine-scheduler/config.yaml`
  and executed against the live instance's homes, endpoints and money. A spawner whose config was
  never loaded from a file is refused in `engine_cmd`, before a process exists. **`rsched/runs/registry.py`** (a shared read-model,
  NOT daemon-owned) derives the catalog and run-index live from the filesystem every rescan — no
  database, no cache files; parsing is memoized per file behind a stat() fingerprint
  (inode+mtime+size, so atomic rewrites always miss), pruned for deleted dirs, copies returned —
  the disk stays the source of truth on every lookup. A request path reads a routine's config
  through that memo (`registry.load_config`), never `load_routine` afresh: a fresh load resolves
  every fs root, and a root on a network share takes 0.4-1.4 s to resolve. The scheduler's own
  scans run in a thread (boot and every `registry_rescan_s`), because a COLD scan pays those
  resolutions — 3.3 s for the routines home at boot on 2026-11-21 — and on the event loop it
  held every request and every fire behind it. Every other derived view lives in
  **`rsched/readmodels/`** (stats, run_health, fileactivity, claims —
  one run's EXECUTION CLAIMS: each effect its own `say`/`note` prose asserts, judged against the
  recorded invocation and its outcome as `supported`, `unsupported` (only where these records
  cover the channel in full) or `uncovered` (a channel an effect can also take outside the
  engine's dispatch log, so nothing is concluded), plus the refusal/rejection chronology the
  records hold, which no later prose can retract — subruntree,
  items — the maintenance index of findings/decisions/bug reports, docs/items.md — summaries —
  each routine's latest finish message, shaped as a fourth item type and merged into the same
  page — and messages — a routine's four message folders, docs/messages.md) on the
  same discipline: `core/memo` fingerprint-caches per input file and makes every miss
  SINGLE-FLIGHT per key (0.340.0: a burst of identical requests — every open tab refetching one
  endpoint on a bus event — computes once while the rest wait and re-read), `readmodels/usage_stream`
  is the ONE parser of workflow-usage.jsonl and `health/stream` the ONE parser of
  health-events.jsonl (plus the blocked-fleet fold behind `GET /api/health/blocked`: the 21
  events that mean WORK THAT WAS DUE DID NOT HAPPEN — `postdeploy_failed`, `fire_refused`, `lane_fire_refused`,
  `fire_paused`, `lane_fire_paused`, `fire_missed`, `lane_fire_missed`, `oneshot_skipped`, `lane_chain_stopped`, `lane_chain_member_skipped`, `scheduler_tick_error`,
  `finish_gate_failed`, `commit_failed`, `backup_stale`,
  `migration_expired`, `migration_due_soon`, `obligation_overdue`,
  `item_dropped_live`, `model_chain_exhausted`, `process_overhead_high`,
  `answer_undelivered` — one row per (event, subject) with a count and the newest
  detail, because none of them can reach a run page, Items row or Stats slice; the count and
  the names are pinned by `tests/test_chain_exhausted_blocked.py`; `readmodels/health/operator_blocks`
  then marks the six of them nothing inside the system will clear — a stale backup, dropped
  fires under a pause, a one-shot consumed unfired, a lane naming a member that is not a
  routine, an answer no run will read — and serves
  `operator_total`, the rail's blocked badge, F796; a row counts there only while its condition
  still holds, `readmodels/health/conditions` — which reads the backup's from `daemon/watches/backup`'s
  kept verdict, never from the share) — a read-model is a pure
  derivation, deletable state, never a writer. The Decisions read model (`readmodels/decisions/catalog.py` — what `/api/questions`, the
  badge, the tab-open notifier and Web Push all read) is memoized per home on the same fingerprint
  over the catalog's own sources (the home listing, every `routine.yaml`, every `questions/pending`
  and `inbox` dir, every `runs/` dir and run `status.json`), so a warm call is a stat pass and never
  a `registry.scan`. What one READ of it carries is bounded at the route (`readmodels/decisions/window.py`,
  F810): every open decision and every answer still in flight whole, the settled ARCHIVE only as
  the `?settled=<n>` newest across the instance (none by default — it was 1.08 MB of a ~1.1 MB
  response the badge refetched every 30 s per tab and counted none of), projected to the fields a
  receipt card reads, with `settled_total` and, when rows were left out, a `settled_note` naming
  the parameters (`?routine=<slug>` narrows to one routine's own) for a routine that reads the API
  with no console in front of it. The Decisions page is the one console reader that asks
  (`questions-store.js` `wantSettled`): the newest 25, "showing the newest k of N" and a button for
  more, released when the page unmounts. A settled row whose `config_patch` nobody has applied or
  dismissed (`patchreceipt.unruled`) is sent at any age, after the window: it still waits on the
  operator, and the Unapplied band and the badge read only what was sent. Its two fitness stamps
  (`config_target_gone`, `config_patch_unfit`) are projected with it, so a card that cannot be
  applied never offers the button. Every answer still in flight also carries its READER
  (`readmodels/decisions/prospects.py`, 2026-11-09): `pickup` is `live` (a run drains it at its next turn),
  `scheduled` + `at` (the routine's own cron, its lane's, or an armed one-shot), `trigger`, or
  `never` + `why` — stated only when KNOWN, so a clock the scheduler has not computed yet leaves
  the row without one. A `never` answer is the operator's again: the page's UNDELIVERED band,
  counted by the header badge, with `POST /api/questions/{qid}/deliver` (one run reads it: a
  finished conversation resumes, a routine gets one manual fire) and `…/settle` (archived as a
  run's consumption would, `settled_by: operator`, no run — `messages/questions.settle`), both
  refusing any row that has a reader (`web/questions/delivery.py`). Two conversation answers
  sat seven weeks as "answered · queued" before this.
  `registry.info(server, home, slug)` answers for ONE directory off the same
  four memos — exactly what `scan(server, home).get(slug)` answers, without walking the home to
  answer it. A row for an ANSWERED question whose record carried a `config_patch` also states
  whether the patch was applied (`config_patch_applied` — `rsched/messages/patchreceipt.py` owns the field
  names and the wording). That one fact has four readers and one writer: the Decisions page's
  settled card, the rail's decisions badge (`static/components/chrome/header-badges.js`, through the
  page's own `unapplied` predicate — an answered patch that never landed is counted as waiting
  on him, D322), `config-optimizer` (which reads the API rather than the prompt), and the asking
  RUN, which gets it on its answer pair (`messages/questions.collect_deferred_answers`) and
  reads it as a line of its state digest (`engine/prompt/digest`). It is true in both directions
  because the `approve & apply` button is what declares it — `config_patch_applied` on the answer
  POST, or `POST /api/questions/{qid}/patch-applied` (`web/questions/patch_verdicts.py`) when the patch
  is applied to a card that was already answered. A question still OPEN that carries a patch says
  so too, and names the control that would apply it (`patchreceipt.pending_suffix`, on the
  digest's open-questions line) — the operator's ruling of 2026-10-23: a prose answer never
  applies, but what the run reads names the one-click action that would. Deliberately not a
  verdict: APPLIED/NOT APPLIED judge an answer that exists and a pending patch is neither.
  **That control is rendered wherever the question is**, from one factory
  (`static/components/decisions/config-proposal.js`): the Decisions page's two card shapes, and the pinned
  blocking-question panel (`components/decisions/answer-form.js` `questionPanel` — the conversation above
  the composer, the run page). Which takes a LIVE question that describes itself: the smaller
  copy `protocol.handle_ask` publishes into `status.json` now carries
  `config_bridge.live_fields` (the patch, the resolved target, the home), because everything
  rendered while a run BLOCKS is built from that copy — the panels through `web/live/streams.py`, and
  this read model's own live row, built from `active.question` with the durable pending record
  skipped by qid. Before F807/R3060 the patch rode only the durable record, so while the run
  waited NO surface could offer the apply — the operator read a blocking question in the
  conversation the run was waiting in, answered it there, and had to go to another page to take
  the change it proposed.
  Answering still never applies a patch (R2189);
  R2778 is only about the asking run being TOLD which happened, after one read an affirmative
  prose answer as approval and planned 600 turns against a live 400-turn ceiling. A row for a
  DECLINED decision says so the same way — `declined: true` + `decision: "declined"` (+ `reason`),
  derived from the answer file by the same `_mark_answered` and owned by `rsched/messages/decline.py` —
  with the same three readers: the settled card renders a red `declined` chip IN PLACE of the
  "answered" one, and the asking run gets the value on its answer pair and a digest line that
  says REFUSED in words it cannot read as a go-ahead. Every
  `/routines/{slug}/*` and `/conversations/{slug}/*` handler takes that
  path; a name the directory does not answer to (a routine.yaml whose `slug` disagrees with its
  dir, a name that is not a slug at all) falls back to the full walk, which is also what keeps a
  URL segment from being joined onto a path.
- **One-shot time triggers (schedule-once, docs/schedule-once.md)**: a spool
  (`.control/schedule-once/<slug>/req-*.json`) armed from the routine page or by a run holding
  `scheduling` (the `schedule_run` action); the daemon's `OneShotManager` fires each due request
  ONCE then CONSUMES the file (auto-deactivate = deletion). A conversation's self-armed one-shot
  is namespaced `conv--<slug>` and wakes the conversation by RESUMING its run ("remind me in 3
  days"). Cooldowns/expiry per request; corrupt requests are dropped, not rescanned.
- **How routines relate to each other — three axes** (docs/lanes-tags.md has the full
  argument). A **LANE** decides WHEN a set of routines fires and in what order; a **SHARED
  STORE** is which files a set of routines reads and writes together, plus the notes channel
  between them; **`tags:`** says what a routine is about and carries no behaviour. They are three
  objects rather than one because they have different cardinalities and different owners. The
  temporal axis is the strictest — cron exclusivity is a hard fact, since a routine in two
  scheduled lanes fires twice — so anything sharing a record with it inherits that cardinality:
  "these five routines share a store" could not be said without also saying "and they fire
  together"; moving a routine to another clock would silently change what it may reach. A
  timing decision would be a permissions decision, with nothing to say so. What a routine may DO
  is none of the three: it is the routine's own routine.yaml, read against the settings pattern
  it follows (docs/patterns.md).
- **Lanes — the temporal axis (D53/D61/D71/D80/D90)**: a lane is an ORDERED list of member
  records — `{"slug"}` — plus a mid-chain-failure policy and, optionally, a cron of its own,
  stored instance-level in `.control/lanes.json` (`rsched/fleet/lanes.py`). Ownership mirrors
  `rsched/scheduling/triggers.py` and `rsched/scheduling/schedule_once.py`: the order several routines fire in belongs
  to no single one of them, so a lane is daemon-owned instance state — **the web RECORDS, the
  daemon FIRES** — and it CANNOT live in a routine.yaml. CRUD is web-written via
  `web/fleet/api_lanes.py` and the Routines page's lane rows (D80: there is no standalone subpage —
  the rows carry run-now/pause/edit, the toolbar above the list creates lanes and holds
  the instance default, and the editors are overlays in `static/views/routines/lane-manage.js`), or
  the `manage_lane` action from a root conversation — including the lane's own cron (R312), so
  lane scheduling needs no operator round-trip. **A routine belongs to AT MOST ONE lane and that
  is ENFORCED**; a lane carries no config and no store, so DELETING one returns its members to
  their own crons and changes nothing else about them.
  A chain fires ONCE, every member in order. A flow with an inbound and an outbound end BRACKETS
  the lane (D90): a dedicated inbound-router member placed first in the order and a dedicated
  outbound-sender member placed last, two single-purpose routines rather than one routine run
  twice.
  "Run lane now" — or the lane's OWN cron (below) — ARMS a
  sequential chain (`rsched/fleet/lane_runs.py`, one in-flight chain per lane, snapshot of member
  records + resolved policy at arm time); the scheduler-ticked **`LaneRunManager`**
  (`daemon/lane_chains.py`) advances it one transition per tick: fire the member at the cursor, wait
  for a terminal state, then per the outcome and `on_failure` (`stop` aborts the rest — any
  non-`ok` outcome counts as failure, a missing/disabled/crashed member too; `continue` fires on)
  fire the next. The chain's end emits a `lane_chain_done` / `lane_chain_stopped` health event
  whose detail reconciles (`chain_detail`, F826): `3 of 5 members ran, 2 skipped (…), 0 not-ok`,
  plus `N not reached` for a stopped chain, counted against the ARM-TIME member list — it used to
  print the log's length as "member runs", so a switched-off member read as a run;
  a member it cannot fire emits a `lane_chain_member_skipped`.
  - **The lane schedule (D71)**: a lane may carry its own `cron` (+ the server `tz`, written by
    the web beside it — the lane editor has the same friendly editor a routine's schedule uses;
    web RECORDS, daemon FIRES). The scheduler arms the chain on the lane's cron — member 0 fires,
    the rest chain on completion — and while a routine belongs to a SCHEDULED lane its OWN cron is
    SUPPRESSED from the fire table (one fire path, no double-firing); its
    Schedule dropdown renders a locked "lane managed" state linking to the lane, the routines
    overview shows the LANE's schedule on the member's row instead of the suppressed cron
    (R313 — `/api/lanes` ships each lane's `schedule_desc` for it). The routine card says the
    same to every other reader: `/api/routines` and the detail payload report a member's
    `schedule_desc` as `Lane “<name>” — <the lane's schedule>` and its `next_fire` as the
    lane's (`lanes.scheduled_lane_by_member`), none while the lane is paused or the member is
    switched off — the routine page's status tile and a routine reading the API both see when
    it actually runs. Clearing the lane's schedule (or leaving the lane) restores the member's
    own cron at the next rescan.
    A lane fire due while its chain is still in flight is REFUSED (`lane_fire_refused`, the chain
    analog of a `fire_refused` overrun). Manual "Run now" on a member is unaffected.
    **No catch-up (D237, operator 2026-11-05).** The fire tables are process memory, so a fire
    that comes due while the daemon is down, restarting or draining — or that the global pause
    skips — is GONE: boot recomputes the next FUTURE fire and lifting the pause makes nothing up.
    *"Remove all catch-up: a fire missed for any reason (pause, restart, crash) is skipped."*
    That reversed three mechanisms, each added for a measured loss, so none is to be rebuilt as
    an obvious improvement: a routine's boot make-up behind `schedule.catchup: run_once`, the lane
    boot make-up (0.329.0, against a `.control/lane-fires.json` watermark every arm stamped —
    a Tue/Thu lane had lost a week of fires to a restart) and the pause-lift make-ups for lanes
    (D156) and routines (D183, one-shots armed while under a quarter of the subject's cadence).
    A pause-skipped fire is still RECORDED — `fire_paused` / `lane_fire_paused`, each carrying the
    subject's `cron` and `next_fire`, because the cost of a skip is the cron interval
    (`daemon/missed_fires.py`); the retired `fire_catchup`, `lane_fire_catchup`,
    `lane_catchup_declined` and `routine_catchup_declined` rows already in the stream are history
    nothing keys on. A fire that came due while the daemon was DOWN is recorded too —
    `fire_missed` / `lane_fire_missed`, from the fire table the scheduler persists on change and
    the next boot reads (`daemon/missed_fires.py`, F960); without it a restart-straddled lane fire
    showed only as a missing heartbeat. A deleted lane takes its `lane-runs/<id>.lock` with it (F825).
    The dashboard's week strip renders the same rule: `/api/schedule/week` withholds a
    suppressed member's cron fires (drawing them would show runs the daemon never fires) and
    ships the lane's own fire times instead; the strip draws a scheduled lane as ONE labelled
    row whose members chain end-to-end at each lane fire (member order), each segment sized by
    that member's average runtime.
    The strip's bars also DRAG (week-grid-drag.js): onto a sibling bar to reorder the lane,
    onto another lane's row to join it, onto the remove strip to leave it, and along their
    own row to re-time the schedule — the lane's cron on a scheduled-lane row, the
    routine's own otherwise, both through the same `schedule.friendly` PATCH the editors use
    (custom crons have no draggable shape and are refused with a pointer to their editor).
- **Shared stores and the notes between them (D67/F335, `rsched/fleet/sharedstores.py`)**: a shared
  store is a directory directly under `.control/group-stores/`; a routine SHARES it by naming
  that directory among its own `fs_write_roots` — an ordinary per-routine setting, user-only like
  every other key there and written by no run. Nothing else records the sharing:
  `sharedstores.sharers()` reads the routines' own files (memoized per file on its stat
  fingerprint), so it cannot disagree with itself and a routine deleted from disk stops sharing by
  construction. A root ABOVE the stores (a meta routine that may write the whole routines home)
  covers every store and shares none. The store reaches a run as an ORDINARY write root —
  nothing injects it; children inherit it with the parent's roots. The harness contract
  lists each store the routine shares with the OTHER routines sharing it; it also states the
  collision semantics: writes are whole-file atomic and LAST WRITE WINS PER FILE, so the sharers exchange
  files under per-routine names (`<slug>-<topic>.md`) and treat shared files as read-mostly. A
  store is also the natural home for what an inbound-end member stages for the outbound-end
  member that follows it in a lane chain (its own `state/` works too). The directory name and
  the `grp-` store names are DELIBERATE: routines address these paths in their own memory — one
  live routine holds `READ /control/group-stores/grp-8bfd2aa6/…` as a standing prevention rule it
  wrote for itself after an incident; several more name a store in a ledger — so moving a store
  would silently falsify agent-authored notes instead of failing loudly. A store's name is an
  OPAQUE handle nothing parses.
  - **Notes (F335)**: the light channel between routines sharing a store. A NOTE is
    coordination; a REPORT is work somebody must ACT on, tracked until answered — and `report`
    keeps that meaning unchanged. A routine writes `<store>/notes/<to-slug>/note-*.json` with an
    ordinary file write (**no new action kind**); the engine renders the waiting notes — from
    every store the addressee shares — into its state digest at boot and DELETES them as it
    reads, mirroring how `inbox/` drains, so a note is delivered exactly once and never becomes a
    backlog someone has to clear by hand. The harness contract names the convention beside the
    stores and LISTS the other sharers — a channel a run does not know about is a channel that
    does not exist. **No approval, no ledger row, no Messages-page item**: a note lives in a
    store only its sharers can write. A note addressed to a routine that does NOT share the
    store would never be read, so the engine's write gate refuses it (`seals.write_gate`
    → `recipients.note_refusal` → `sharedstores.note_refusal`, for write_file / edit_file / mkdir
    / a move's destination), naming the routines that do share it and an addressed `report` as
    the channel that reaches the one it meant — and so is a note to a sharer that starts no run,
    with the sharers that do read suggested instead; deleting a stranded note stays allowed. Sharing is read LIVE from the
    routines' own files, so a routine that drops the root loses the channel in both directions at
    once. Delivery never starts a run: the addressee picks its notes up when it next runs, which
    for a lane chain is the same chain or the next.
- **Config changed while a run is LIVE** (`rsched/settings/configflow.py`, F337). A run reads
  `routine.yaml` at boot and composes its prompt once, so a mid-run config edit lands on disk with
  the run unaware — except for the ad-hoc live paths the system had grown (an access-request
  decision bridges into the live policy via `engine/asks/grantoverlay.py`; the `/rules` picker pushes an
  added rule through `control.json`). So "I changed it while it was running" meant two different
  things depending on the field, and the run was never told either way. The fix is not more live
  paths: it is ONE classification table, `configflow.CLASSIFICATION`, mapping every `RoutinePatch`
  and `ConversationPatch` field to **LIVE** (the engine adopts it at a turn boundary — `budgets`,
  `deliberation`, `grants`) or **NEXT_RUN**, each with the reason the operator is shown.
  `tests/test_configflow.py` fails on a patch field the table does not declare, so a new config
  field cannot be added without deciding which half it is in — that guard IS the anti-drift
  mechanism. The table is the UNION of both models, so it is not what a decision's
  `config_patch` is checked against: `configflow.ROUTINE_PATCH_FIELDS` and
  `CONVERSATION_PATCH_FIELDS` are read off the two request models (the same test file holds each
  to the body its PATCH route takes); `settings/config_bridge.patch_shape` refuses, on the turn the ask is filed,
  any key outside the surface the apply will PATCH — a conversation's own proposal (the record
  lands in a conversation) against `ConversationPatch`, everything else against `RoutinePatch`.
  The VALUES follow (`settings/config_values.py`: schedule, grants, outcome, model roles, catalog
  machines), and last the apply route's own request MODEL over the whole body (`model_value`),
  so a field of the wrong type is refused too. Every check that needs only the server is
  `config_bridge.standing_problem`, which the Decisions page re-asks of a STORED patch on read
  (`readmodels/decisions/prospects` → `config_patch_unfit: <why>`): a record filed before a
  check existed renders read-only with its reason and keeps only "dismiss the patch".
  **A THIRD surface is the INSTANCE's own config** (operator, 2026-10-19), named by the patch
  as `{"server": {...}}` and applied by `PATCH /api/settings/server`
  (`web/settings/server.py`). Its vocabulary, `configflow.SERVER_PATCH_FIELDS`, is an
  ALLOW-LIST rather than a model's field set: it names only fields with a validated runtime
  writer behind them (the sandbox mode and the other runtime knobs, and the single-name
  POINTERS into the catalogs), so the auth tokens, the bind address, the homes and the
  credential-carrying catalogs are sealed by omission — and a field added to `ServerConfig`
  tomorrow is sealed on the day it lands. `config_bridge.server_shape` refuses a stray key, an
  empty body, and a body MIXING `server` with routine fields (one patch, one apply route: a
  mixed body would half-land and settle the decision as handled). The allow-list is enforced
  again IN the apply route, which is the half that makes it a boundary rather than a caller's
  restraint. Before this surface existed a run holding the operator's explicit approval for an
  instance-wide change had no mechanism to land it at all, and two approved changes sat 10 and
  3 days unapplied (R2702).
  **A FOURTH surface is ONE ROW of the model catalog**, named by the patch as
  `{"model_row": {"name": <row>, …}}` and applied by
  `PATCH /api/settings/models/<row>/row` (`web/settings/models.py`). The third surface seals
  the catalogs because an entry carries credentials — true of an ENDPOINT (`api_key`,
  `key_env_file`, `key_var`) and of nothing on a MODEL, which is a pointer at an endpoint plus
  per-model attributes. So the seal is kept where that reason holds and lifted where it does
  not: `configflow.MODEL_ROW_PATCH_FIELDS` admits exactly `endpoint`, `context_tokens`,
  `temperature`, `max_tokens` and the three modality bits, and `config_bridge.model_row_shape`
  refuses a body that names no row, names no field, mixes surfaces, or names one of the
  excluded ones. CREATION and DELETION stay operator-only (the route 404s on a row that does
  not exist), `endpoints` stays operator-only entirely, and a row's `name`, `model` and
  `fallbacks` are excluded because changing one replaces the model rather than adjusting it.
  The gap it closes: a routine can measure a provider symptom down to one row and one leaf —
  a model whose endpoint enforces a constrained-decoding grammar its predecessor did not — and
  could propose the fix only as prose the operator retypes in Settings.
  **A patch the routine's OWN `config_confirm` dial permits is APPLIED without a click**
  (D191's third step). The engine still writes no config: the ask seam
  (`engine/asks/patchqueue.take`) judges the dial, QUEUES the request
  (`rsched/settings/autoapply.py`, the spool idiom of `pending.py`/`pending_edits.py`) and tells the
  asking run on that turn, so it never waits for an answer that is not coming; the WEB layer
  drains the spool in a background loop of its own lifespan (`web/routines/drains.py`)
  and applies through `routines/patch.apply_updates`, the one validated writer — so
  `daemon/` still imports nothing from `web/`. The dial is read AGAIN at that boundary from
  the routine's current config: a request queued while the dial permitted it does not apply
  once the dial is down. Four things are never autonomous whatever the dial says: the SEALED
  set, a patch naming another routine, the `{"server": …}` surface (a per-routine dial cannot
  speak for the instance), and an ask that also needs an ANSWER (options, blocking, or a typed
  access request) — each keeps its decision card. A refusal at the boundary, a failed apply
  and a full spool all fall back to the ordinary card, because a config change that neither
  applied nor asked is the one state this surface must never reach.
  `"outcome": null` clears the outcome contract: `patch_routine` keeps that one explicit null,
  which its `exclude_none` dump would otherwise read as "not sent".
  Both PATCH handlers call `routines/live_signal.signal_config_change`, which writes a
  `config_change` signal into the live run's `control.json` (the seam that already exists for
  reaching a running run); `engine/switches.apply_config_change` adopts the live half at the next
  turn boundary and appends ONE `ENGINE NOTE` naming EVERY changed field and which half it is in,
  with a `user_injection` transcript event beside it — so the change is in the conversation the
  model can see, never a second invisible mutation path. Edge-triggered through the same
  applied-ts ledger as the model/deliberation/rule switches (a resumed leg never re-fires a stale
  signal), and per-field best-effort: a value the run cannot use is logged and left for the next
  run rather than ending a live run, and the note still says the field changed.
- **What DONE means — three questions, three owners** (reports/goal.md; operator orders
  2026-08-14 and 2026-09-05). A run should stop on a MEANING-level condition, not only on budget
  walls; a routine should be able to finish for good. The two questions have different
  owners; a third one — what a run must never do — belongs before the action:
  - **What one finished run leaves behind** is the recipe's `## Done when`
    (`library/donewhen.py`): one `- d<n> · <stage> — <outcome>` line each, in `main.md`, where the
    design of a run already lives and changes (the improver, a recipe revision, `write_recipe`).
    It is re-asked every run and never "already met". A run the operator starts by hand with a
    one-line BRIEF (`runs/brief.py`) answers for its GOALS instead (next item).
  - **What a person asked of THIS run** is its GOALS (`engine/goals/goals.py`, the `goal` action in
    `engine/goals/goalops.py`): `b1`, `b2`, … — the brief seeds `b1`, and the run transcribes anything
    a person asks for while it runs. ONE mechanism for routines and conversations, because the
    rule that kept a run from setting its own goals is the one it enforces: the run is the
    SCRIBE, never the author. Every goal carries `quote`, the person's own words, and the engine
    finds them in what the person wrote to the run (the brief, a conversation's first message,
    every user-channel message and answer — never a report or another machine `via`, never the
    routine's recipe) or refuses the goal; rewording or dropping one needs words written AFTER
    the ones it came from. `check` meets the finish's claim judge. The ledger lives in the
    transcript (each goal observation's `ledger`, a finish's `stopping_update.goals`), so a
    resume, a rewind and a branch read it back exactly. What differs by mode is only WHEN a goal
    must be met: a routine run's main finish accounts every open goal met or unmet; a
    conversation is one continuous run whose goals outlive each reply, and a reply that declares
    `final: true` must meet every open one (`final: false` hands back with them open).
  - **When the ROUTINE is done for good** is the operator's FINISH LINE
    (`state/finish-line.json`, `runs/finishline.py`): zero or more OUTCOMES, all of which must
    be reached, plus an optional `until` date after which it stops either way. Every outcome
    names its JUDGE — `date` (the calendar decides, no run involved), `run` (a run claims `met`
    with evidence, checked against its transcript) or `you` (a run reports the distance and may
    never claim it). The web (`web/routines/finishline.py`, the settings page's one accept) is its only
    writer for what a person sets; no run writes the file (`engine/files/seals.py` seals it by path). The
    engine stamps only what a run's finish reported: a distance per open outcome, `met` on an
    outcome the run proves.
  - **What a run must never do** is held before the action by permissions, rules and reminders;
    what none of them can hold is a line of the recipe's `## Never`.
  THE ACCOUNTING (`engine/finish/accounting.py`): a depth-0 main finish carries an `accounting` FIELD —
  one entry per Done-when line (`d<n> met|unmet|not due: <why>`) and per open outcome
  (`g<n> distance: <what remains>`, or `g<n> met: <evidence>` where the run is the judge). The
  finish gate sets aside a finish whose accounting is missing a line, bare, a PLACEHOLDER, or
  claims what its
  line cannot be (the R108 one-extra-turn shape; the reserved-finish turn and a follow-up reply
  after the run ended owe nothing). It checks presence, shape and a content FLOOR, never
  semantics — a field, not
  prose in the summary, because verdicts read back out of prose were lost one time in six.
  The floor (`accounting.is_placeholder`) refuses an evidence clause of fewer than two words,
  or one made only of words a real account never consists of alone (`test`, `tbd`, `n/a`,
  `ok`, …), naming the offending entry verbatim so the model sees what it wrote; it is
  calibrated on the fleet's own entries — the shortest LEGITIMATE ones are two-word `not due`
  accounts like `no filing`, which is why the rule counts words and not characters (F748:
  `birthday-admin:20261022-080004` finished `ok` carrying `d1 met: test`). Whether a `met` is
  TRUE is the claim verifier's separate question. The
  accounting lands in the run's `status.json` (the runs table, the dashboard), the finish line's
  distances and one `stopping_update` transcript event; the next run's digest carries the finish
  line and what the last run left `unmet`, said ONCE at boot and never per turn
  (`engine/prompt/finish_digest.py`).
- **Retirement — a routine that finishes for good** (`runs/retirement.py`, operator order
  2026-09-05: routines want "the ability to disable themselves once they think they reached it").
  Reaching the finish line has a consequence, arranged so that nothing writes config.
  `registry.RoutineInfo.retired` is DERIVED from the finish line (memoized on its file and the
  date); the scheduler builds no fire-table entry and makes up no missed fire for a retired
  routine; a lane chain records the member `outcome: "skipped"` and moves on. That is the whole
  of "disabling itself" — editing the finish line puts the routine back on the next rescan;
  `enabled` is untouched. Making it permanent is a CLICK: ONE `goal-reached` card on the
  `pending.py` bridge, queued by whichever party completed the line — the finish that proved the
  last run-judged outcome, the scheduler's tick when a date or `until` passed, or the operator's
  own save of an outcome only they judge (deduped, because a reached line stays reached).
  Approving writes `enabled: false` through `patch_routine`, the one config writer; declining
  reopens the met outcomes so the routine resumes — except for a line the CALENDAR reached, which
  cannot be declined (reopening changes nothing a date decides): its date is changed on the
  routine page; that save withdraws the card. Doing nothing leaves it stopped with the card
  standing, which is the honest third state. A retired routine reads as `finished` on the
  dashboard and the routine page — distinct from `disabled` — and its setup surface carries a
  NOTE saying so, with no remedy: a diagnosis offering to undo a finished job reads as a defect
  report on a routine that did exactly what it was for. Lane membership and roots are left
  alone, so reopening costs nothing.
- **Recipe revisions — a run proposing a change to its OWN recipe** (`engine/finish/recipeproposal.py`,
  D200, operator requirement 2026-10-19: *"I want recipes to suggest a change in their recipes
  themselves when they finish"*). The home is the ENGINE FINISH SEAM, not a general rule (which
  reaches only routines whose config holds it) and not per-recipe text: every finishing routine
  run is ASKED, in the digest's FINISH block beside what its accounting owes
  (`engine/prompt/finish_digest.py`) — modelled on D195's known-flaw prompt, which likewise asks for
  something a run would otherwise never volunteer. The ask is NOT in the harness contract: that
  body is the always-on engine contract held to a shrink-only budget
  (`tests/test_prompt_budget.py`), where new prose is paid for by cutting prose.
  The ANSWER rides the run's own summary, one `RECIPE REVISION: <file> — <change>` line per
  revision, exactly as D195's flaw answer rides prose rather than a new action field. Because a
  scheduled run holds no `write_recipe` (the decision row's constraint: vodafone-outage-claims'
  own `main.md` d17 asked this of itself on 2026-10-20 and the engine refused the edit), the
  lines become ONE `recipe-revision` card on the `pending.py` bridge, deduped on the lines
  themselves — the same gap noticed next run is one card, new reasoning is its own. A line that
  says there is NO revision files nothing (`recipeproposal._is_null`): its opening clause — cut at
  the first dash, semicolon, colon, comma or sentence-ending full stop, never at the dot inside
  `main.md` — is a closed null wording, optionally scoped to nothing but files and recipe words
  (`none needed in main.md/stages/`, `no change to the recipe`). Approving
  (`web/pending/recipe_revision.py`) does not write the recipe from out here: the proposal is prose,
  the reasoning is in that run's transcript, so it ARMS the unlock that already exists
  (`runs/revise.py`) and resumes the proposing run with its recipe writable — the "grant the
  capability at that moment" half of the same constraint, through one unlock path rather than a
  second that can drift. The leg it arms is NARROW (`engine/finish/reviseleg.py`, the marker's
  `leg: "edit"`): recipe edit kinds + `finish`/`report`, a 12-turn backstop, a finish that owes no
  accounting, job checkpoint, verifier challenge or rule assist (`finish/rungs.Rung.on_revise_leg`),
  and an ending that changes only the recipe and the leg's own record — the run keeps its
  proposing leg's verdict, health record and outcome reading, `result.md` gains the leg's line
  instead of losing the run's summary, and the usage fold reads the leg's `leg: "revise"` row as
  spend only. A D198 invitation and the run view's checkbox keep the full leg. The APPROVAL
  itself is not consumed by the arming (`runs/revise.py`, shaped like
  `daemon/reap/resume.py`): the approved lines — the operator's own wording where he edited them
  — are written to a durable record in the proposing run's dir BEFORE the resume is asked for,
  the card stays on the Decisions page, and only a finish the LEG AUTHORED drops it. A card
  already RENDERED when the row leaves the store retires itself on the route's 404 (F986,
  `views/decisions/recipe-card.js`): that status means the row is gone, so the click is not handed
  back — the band reloads and the card goes, with a toast saying nothing was resumed. Every
  other failure (a 500, a dropped connection) leaves the row where it is, so it keeps the toast
  and the re-enabled buttons, which is F885's rule for the 409 read off the opposite status. A leg the
  engine ended instead (its first model call exhausting the fallback chain, a spent reserved
  turn, an abort) took no action, so the approval is still the operator's to spend, the result
  says the edit was not made, and a plain second `apply it` re-sends the RECORDED text rather
  than reverting to lines he had replaced. `MAX_ARMS` legs per card is the bound that keeps
  that from becoming a loop, and the cap's refusal is the same predicate the card renders
  (`recipe_revision.with_revise_state`), so it is never discovered by clicking. That predicate reads the daemon's
  own active map beside the run's status, because a terminal `status.json` is not yet a
  resumable run: the engine writes it before its process winds down and the reap drops the run
  only once that process exits, so a status-only reading left the whole tail enabled while
  `resume` refused — naming the run being resumed as the one in the way. A resume that was
  REFUSED gives its attempt back: no leg ran, so none was spent — and it withdraws the approval
  MESSAGE it had already filed, which rides a live via and would otherwise wake the run as an
  ORDINARY leg, told to edit a recipe whose unlock that same refusal had just cleared. A run that ALREADY holds recipe self-write is asked the same question
  and files no card: it makes the edit, and the autocommit carries it. The card's lines are
  EDITABLE before approval (F790, operator requirement 2026-10-27: *"we need an edit option for
  the proposed revisions to a routine's own recipe at the end of its run"*) — prose has no patch
  to adjust, so rewording the lines IS editing the proposal, and the reworded lines ride the
  approval as a body (`recipe_revision.Edited`),
  capped server-side at `MAX_LINES` because a cap the card enforces is not a cap, and an edit
  cleared to nothing is refused rather than falling back to wording the operator deleted. The
  instruction has a SECOND framing for that branch: a leg told his sentence is its own cannot see
  where the two differ, so it would implement and defend wording it never chose. Discarding asks
  WHICH of two true things happened — not wanted, or *already made by hand* — because
  `pending.notify_proposer` quotes the reason verbatim to the routine, and the single old reason
  ("the revision was not wanted") was a lie in the second case, from which its next run then
  reasoned.
- **Checking the claims** (`engine/finish/verifier.py`). The accounting proves a run ANSWERED for every
  line; it cannot prove the answer TRUE, so a run could write `d3 met: PDF verified` having never
  opened the PDF. Each `met` is therefore checked once, by a second call on the `tool_call` role —
  a fresh context, and a second MODEL only when that role resolves to a different one (an unset
  role runs the system model, as an unset `main` does; `rsched validate` names a routine whose
  verifier shares its main model as `NOTE verifier`) — asked whether the run's own transcript
  tail supports each claim. A line
  whose producing stage this run never entered carries that as a HINT the judge reads under the
  claim (`verifier.hinted`, F620) — never a verdict of its own: stage entry is detected from
  module reads and the run's phase cursor, which a run that did the work in full can lack. The design
  is dominated by the two ways this could be worse than the problem:
  - **False blocks** — a judge that blocks on doubt strands finished jobs over evidence outside
    the tail it was shown. So it is FAIL-OPEN at every level: an unavailable endpoint, an
    unparseable answer, a claim the judge did not mention, and anything short of an explicit
    `supported: false` all ACCEPT; the prompt says absence of evidence is not evidence of absence
    and to be generous. `unmet` and distances are never judged; a finish that claims nothing
    met pays no subcall at all.
  - **A livelock** — a stubborn model and a stubborn judge would trade refutations until the
    budget dies. So a line is challenged AT MOST ONCE per run (`loop._challenged` — per reply in
    a conversation, and rebuilt on a resume from the deferrals' `claims_unsupported`, so a
    restart does not reopen the argument): the finish is
    set aside one turn with the objection and how to overrule it — CITE THE ACTIONS, which turns
    produced the outcome and the identifiers that match, and `do not concede a line you did the
    work for`, because a run that read the objection as unanswerable filed a false `unmet` about
    its own finished work and a false `unmet` is worse than a missing one (F620); if the model
    re-asserts the same verdict it STANDS. The disagreement is then recorded — `disputed` on a finish-line
    outcome and in the `stopping_update` event. The engine gets one intervention, the model keeps
    the last word, and the operator gets the audit trail.
  - **The judge is itself measured** (D259, the JUDGE EVAL SET). Every objection it raised is a
    case (`engine/finish/judgecases.py`): the claim, the objection (the deferral's `objections`, or its
    message for one archived before that field), the finish summary, and the tail and action
    record rebuilt as they stood — so a re-asked judge reads what the first one read — plus
    whether the run conceded or re-asserted. `rsched judge-evals collect` gathers them into
    `.control/judge-evals/` (`rsched/measures/judgeevals.py`; transcript text, so never the repo); a
    person labels who was right on the Stats page (`judge` / `run` / `unclear`, a later label
    replaces an earlier one); `rsched judge-evals score --model NAME` re-asks every decisively
    labelled case through the verifier's own call (`verifier.ask`) and records the agreement.
    A model PASSES at 80% over at least 10 labels; `rsched validate` names a routine whose judge
    model has not (`NOTE verifier`, silent while the set is too small to measure), and
    `tests/test_live_judge.py` (`RSCHED_LIVE_TESTS=1`, a candidate in `RSCHED_JUDGE_MODEL`) is
    the check a judge model passes before it is switched. `judge-evals sample` re-asks a few
    cases unlabelled — how many objections a model would raise again.
- **Event triggers fire through the same seam** (docs/triggers.md): the webhook route
  (`web/routines/webhooks.py`, POST `/api/webhooks/<slug>/<token>` — the ONE unauthenticated API route:
  constant-time token compare, generic 404, 64 KiB cap, rate limit + spool cap, rejections logged,
  payload never echoed) only RECORDS events durably in the `.control/triggers/<slug>/` spool
  (request-file idiom, like restart.request); the scheduler-ticked **`TriggerManager`**
  (`daemon/managers/triggers.py`) turns them into fires — the trigger analog of overrun is QUEUE, not skip:
  N events while a run is active/queued/cooling coalesce into ONE fire, each event still landing as
  its own inbox message for that fire (deterministic filenames → exactly-once across crashes).
  `cooldown_s` per trigger (default 60, `triggers.DEFAULT_COOLDOWN_S`) bounds trigger-fire frequency, so a leaked URL can't burn
  budget; `state.json` in the spool is the daemon-written fire ledger the Triggers card renders.
- **API auth is two-tier (R94; operator decision 2026-08-05: ENFORCE — superseding D68's
  earlier "leave as-is")**: the PRIMARY bearer (`config.yaml token:`) is the human/web
  credential and authorizes everything; the ROUTINE bearer (`routine_token:`, generated by
  `first_boot.ensure_config` when absent — an existing config gains it at the next daemon
  boot) authorizes read-only methods plus an explicit non-config allowlist
  (`web/auth.ROUTINE_TOKEN_MUTATIONS`; empty today — the wild-usage survey found only
  reads plus the config writes this seal stops). The
  engine injects the routine token into util subprocesses as `RSCHED_API_TOKEN`, and the
  calling routine's slug as `RSCHED_ROUTINE` — both declared-only like every other injected
  name. `RSCHED_ROUTINE` is WHO is calling, the one thing a util cannot be told by its own
  caller: a routine cannot forge its environment, so a util handed it can scope itself to the
  caller rather than to an argument (the `ftp` util resolves `{routine}` in a source's base
  directory with it, which is how one shared credential serves many routines with nothing
  configured per routine). F868 adds the other axis: `RSCHED_LLM` (the configured endpoints
  plus which one each model ROLE resolves to) and `RSCHED_LLM_KEYS` ({endpoint: api key} for
  the role endpoints only) are WHERE this routine's inference goes — `endpoints/routine_env.py`
  assembles both from `endpoints:` and each endpoint's own key ladder, `llm_env_vars()` keeps
  them out of the Settings "needed secrets" list, and a key for any OTHER endpoint stays behind
  its own `secret:<NAME>` grant row. Before it, every LLM-calling util hardcoded a provider,
  so a routine configured for a local model still sent its prompt to a cloud one
  (`engine/actions/exec_env.extra_secrets`, overriding any secrets-store value for that reserved
  name — UNCONDITIONALLY, because a guard written `if routine_token:` fails OPEN on a blank
  value and then hands the util whatever the central store holds under that name, which on this
  instance was byte-for-byte the primary console token; an empty routine token now reaches the
  util as an empty string and fails visibly against a 401). So a run holding the API secret can
  READ the daemon API but every config-mutating
  route (routine/conversation PATCH, permissions PUT, grant decisions, settings, triggers,
  lanes, schedule spools) answers 403 with a pointer to `ask_user config_patch` — the
  HTTP flank of "config is the user's" is sealed, mutating routes are primary-only BY
  DEFAULT, and opening one to routines is an explicit allowlist edit with its reason.
  **"Read-only" is not "may read anything"**: `ROUTINE_TOKEN_DENIED_READS`
  (`/api/fs`, `/api/debug`, `/api/settings`, `/api/search`, `/api/routines/*/secrets`,
  `/api/desktops`, `/browser-view`, `/desktop-view`, matched as SUBTREES segment by segment,
  `*` standing for any one segment) is refused to the routine token with a 403 carrying
  `WWW-Authenticate: Bearer error="insufficient_scope"` and a detail naming `read_file` as how a
  run reaches a file it may read. The first five hand a jailed util exactly what its Landlock
  roots forbid — any directory listing on the host, every central secret NAME with the utils
  declaring it, every routine's OWN secret names with the store's host path, the daemon's own
  stacks, and full-text search over every routine's transcripts and notes. `/api/desktops` is
  the agent-desktop fleet WITH each desktop's screen token — a keyboard on another routine's
  computer, which the broker itself keeps behind `DESKTOP_OPERATOR_TOKEN`, a secret no routine
  is granted — and the two relayed screens are the operator's for the same reason. Every tier decision reads the path the ROUTER dispatches on (`auth._route_path`), never `request.url.path`, which Starlette re-parses from the decoded
  path so that an encoded `?` or `#` in a segment ends it early. No HTTP route accepts a
  stream ticket at all: the console's two live streams — the global bus (`/api/events`) and a
  run's tail (`/api/runs/{id}/events`) — are WebSockets (`web/live/streams.py`), each admitted by ONE
  single-use, 60 s ticket spent on its own handshake (`streams.admits`). They are WebSockets
  because an EventSource holds one of the ~6 HTTP/1.1 connections a browser keeps per origin,
  and the bus plus a tail per live view filled that pool by the fourth tab (F606).
  Being WebSockets also removed the only thing that had bounded their LOAD: a tail polls the
  I/O pool twice every `POLL_S` (0.4 s) for as long as it is open, and until 0.376.0 the
  browser's connection ceiling plus the transcript tail's three-tail ration capped how many could be
  open at once. The server now carries that bound itself (`web/live/ioload.py`): a socket holds one
  of `MAX_LIVE_STREAMS` slots for its life, derived as `POOL_WORKERS - SLOW_IO_RESERVE` so the
  SSH and provider-probe callers — which hold a pool thread for SECONDS — always have threads a
  stream poll cannot be holding; past the ceiling a socket is closed 4429 (`CLOSE_BUSY`) and
  `static/data/live-tail.js` backs off and catches up over REST. `GET /api/debug/threads` reports
  `streams.live / ceiling / refused` beside the pool itself.
  Cross-routine FILE reads (`/api/routines/{slug}/file`, `/api/runs/{id}/file`) are the same
  class and deliberately NOT denied yet: one routine was granted a sibling's transcripts on
  purpose, and that grant has to
  be re-expressed as an fs-read root before the door closes. What they reach stays inside the
  run homes, though: every web file read (and an artifact delete) proves containment on the file
  as OPENED (`web/files/containment.open_within`, the kernel's `/proc/self/fd` name for the descriptor),
  because a check made on a path before the open can be raced — a util swapping a directory of
  its own for a symlink between the two had the console read, for it, a file its jail forbids.
  **Every http response carries `Content-Security-Policy: object-src 'none'; frame-ancestors
  'self'`** (`web/middleware.SecurityHeaders`, outside the routes and their auth so the 401/403 refusals
  carry it too; a WebSocket scope never reaches an http middleware, like the timing one). Two
  directives and no more, deliberately: a `blob:` document INHERITS the policy of the page that
  made it, and the console renders every artifact from a blob, so a `script-src` would stop the
  inline scripts of every HTML artifact a run writes — those are safe because the frame is
  `sandbox="allow-scripts"` with an opaque origin (`components/files/blob-tab.js`), not because a policy
  stops them running. `index.html` has one inline theme script and `el()` sets `style=` all over
  the frontend, so `default-src`/`style-src` need that script hashed and `'unsafe-inline'` first.
  The wider policy (hashed theme script, `style-src`, a `frame-src` naming the browser-view
  relay) waits on artifacts being served from their own route. `object-src` costs nothing: no
  viewer builds an `<embed>` or `<object>`, and a PDF renders in an `<iframe>`. `frame-ancestors
  'self'` costs nothing either: every frame the console builds is this origin or a blob of it,
  which is exactly why the noVNC screens are RELAYED through `web/screens/relay.py`.
- **Search** (`rsched/readmodels/search/`, `web/fleet/api_search.py`, the console's
  `components/chrome/search-box.js`, focused by `/` or Ctrl-K): SQLite FTS5 over both homes' PROSE —
  transcript say/note/finish/questions/answers/user messages (gz + subrun trees included),
  result.md, history/ archives, LEDGER.md and its `.ledger/` archive, `.memory/`, pending decision records, recipe
  files; NEVER config, state/, inbox, artifacts, `.util_outputs/`, `.doc_cache/`, or tool observations
  (bulk, and where a leaked secret would live). The db (`<routines_home>/.control/search.sqlite3`) is a PURE
  CACHE of the filesystem — delete it and it rebuilds; per-file stat fingerprints drive
  incremental refresh (newest runs first, budget-bounded with a per-pass progress
  guarantee) and prune rows for files retention removed. Within a file it is incremental
  too (`rsched/readmodels/search/incremental.py`): a plain transcript that only GREW is indexed
  APPEND-ONLY from the byte offset already indexed, since a live run's transcript grows all
  day and re-extracting it whole on every maintainer pass cost ~68 ms for a 2.1 MB / 597-doc
  file against ~0.6 ms appended. Everything else — a shrunk file, a new inode (an atomic
  rewrite), a rotated `.gz`, any other kind — takes the whole-file path unchanged, and a
  schema change needs no migration because the version mismatch rebuilds the cache. ONE writer: the daemon/web
  process (a lifespan maintainer task + a ~2s query-time top-up) — engine subprocesses
  never import it. Raw FTS5 syntax passes through when it parses; anything else falls
  back to escaped-phrase terms, and an empty/unsearchable query is a 400, never a 500.
  Hits carry {home, slug, run_ts, sub, kind, turn, phase, snippet} and the client groups +
  deep-links them (`#/run/<slug>:<ts>[?sub=…]`, `#/conversations/<slug>`, `#/questions[?focus=<qid>]`,
  `#/routine/<slug>`). See docs/search.md.
- **Self-update restart** (`daemon/restart.py`, `restart_action` is the whole state machine):
  dropping the sentinel is NOT a drain and calling it one misleads. A pending restart never
  blocks a start — the scheduler keeps firing runs and conversations normally — and the exit
  comes only once `runner.active_states()` has been empty for `RESTART_IDLE_S` (10 s), at which
  point the `draining` gate goes up against a fire racing the SIGTERM window. It never kills a
  run, and it DEFERS with no deadline while any run is parked (`waiting_user`/`paused`): never
  restart out from under a dialogue. A LANE CHAIN would otherwise starve the gap — the boundary
  between two members is 5 s wide against a 10 s window — so `LaneRunManager._fire_next` HOLDS
  the next member while a restart is pending and nothing else is active; the member fires on the
  new code at the first tick after boot. Under systemd `Restart=always` relaunches on the
  committed code (`uv run` re-syncs deps); under Docker `restart: unless-stopped` does, and its
  restart manager gives up after ONE failed start — so verify every bind source exists before
  dropping the sentinel.
- **An EXTERNAL restart** (a deploy, `systemctl restart`, a container replacement) runs none of
  that state machine: SIGTERM arrives from outside and uvicorn bounds the graceful shutdown to
  10 s, so the exit cannot wait for runs that last hours (F746). `rsched drain`
  (`cli/live_runs.py`) is the before-half the deployer runs — it pauses scheduling, waits for the
  in-flight runs and exits non-zero naming what is still running, so `&&` stops a deploy instead
  of eating a run. The after-half is two things: the shutdown half of `web/lifespan.py` writes the
  deliberate-shutdown mark on ANY graceful SIGTERM (`restart.mark_graceful_exit`, leaving a more
  specific self-update reason alone), and the boot RE-OPENS a run that mark attributes to a
  restart (`daemon/reap/resume.py`) rather than closing it `aborted`. Capped at
  `RESTART_RESUMES`, held by a global pause, never applied to a parked run (its question is
  durable) nor to a crash or an OOM — nothing is restarted on a cause nobody established.
  Orphaned runs claiming to be alive are still closed out at boot;
  what changed is that a restart-caused one does not stay closed. The recovery note it files
  READS the leg's dead children off `run.dir/sub/*/transcript.jsonl` (`daemon/reap/deadchildren.py`)
  instead of asserting they are gone: one line per child with turns and no finish — label, turn
  reached, the `say` of that turn, and the transcript path — so the resumed leg reads what each
  child left rather than re-issuing work that is sitting in the same run dir.
  **Where no mark exists, the boot reap still answers a narrower question than "why"**
  (`daemon/reap/orphan_cause.py`, R2928): WAS this process tree replaced while the run was alive?
  pid 1's start time (`/proc/stat`'s `btime` plus `/proc/1/stat`'s `starttime`) against the run's
  last status write decides it — YOUNGER means the whole CONTAINER was recreated, which is why no
  mark was written, since nothing in this tree performed the stop; OLDER means the container
  lived and the daemon alone died, a different investigation that should not wear the container's
  verdict. So `unknown` splits into `container_recreated`, `daemon_died` and a residual `unknown`
  that now means /proc itself could not answer. The measurement is what three runs across two
  routines had called unreachable: on 2026-10-26 pid 1 was 54 s YOUNGER than the orphan rows, and
  three kills in two days were all container recreates. WHAT recreated it — a compose restart
  policy, a healthcheck, a deploy, an auto-updater — is outside the namespace and is the
  operator's to find; the inference never overrides a mark, and never claims an OOM (the reap's
  own `classify_cause` owns that question from the dead engine's peak RSS). What none of that answers is
  whether the instance that came back is HEALTHY and serving the build it was deployed from, and
  until R2428 nothing did: `rsched postdeploy` (`cli/postdeploy.py`, the reads of
  `daemon/postdeploy_probe.py` over the pure checks in `daemon/postdeploy.py`) is the operator's
  own after-half — served version vs the checkout plus `/api/status`'s `build_skew`, backup freshness through `readmodels/backup_state.staleness`,
  state-path ownership against the uid that owns `routines_home`, and which instance answered —
  one line per check, exit 1 only on a FAIL, one row per session in `.control/postdeploy.jsonl`.
  Every judgement is a pure function over passed-in inputs, so the checklist is provable without a
  live instance; the reads (one GET, the stats) are the probe's and the append its caller's. That GET
  says WHY it got nothing (`refused`, `timeout`, `auth`, `server-error`, `bad-url`,
  `not-status`), the command asks again for up to `STATUS_WAIT_S` (60 s) while the why is one
  time can change, and `served-identity` words each as its own next move — one 10 s read during a
  restart's request burst once FAILed a healthy deploy as "check you are on the right host"
  (0.563.0). The daemon's own post-boot run passes `wait_s=0`: it polls its port on its own
  schedule.
- **Aborting a run** (`runner.abort` → `engine_process.abort_process`, behind the run page's abort,
  a conversation's stop, a background task's cancel and `rsched abort`): SIGTERM to the engine's
  process group, SIGKILL `KILL_GRACE_S` (10 s) later if it is still there. It names the RUN —
  `abort(run_id, home)`, the id and home the web route already resolved (`daemon/active_runs.py`,
  D247). By slug it aborted whichever run of that routine the active map held, and that map was
  keyed by slug across the three homes, so a routine, a conversation and a background task
  sharing a slug were one entry: the second to fire was refused as an overrun of the first, and
  one abort could stop the other's run. The map is keyed `(home, slug)`; the run id is not the
  key, because each home claims its run dirs independently and `slug:run-ts` can name a run in
  two of them at once — an id no home was given for aborts nothing rather than guessing. A pid read from a
  status.json can outlive its process, so it is signalled only while it still names a process
  (not a thread the kernel gave that id since) outside the caller's own process group — an
  engine leads a session of its own, and a stale pid once aimed both signals at the daemon. The
  engine's handler
  records WHO the signal is and then raises the abort flag (`engine/loop/control.signalled`: `abortmark.record_signal`, then
  `request_abort`), which the loop reads at every turn
  boundary and right after a model call — no signal interrupts a model call, so a stop that lands
  in one waits for the call or for the SIGKILL. A util, script or `shell` command in flight is
  the one thing the flag must reach mid-turn: it leads a process group in a session of its own,
  which neither of the daemon's signals touches — the engine's wait on it was its only clock.
  `process.run_jailed` therefore asks the run's abort check (`RunContext.aborted` — the flag,
  or a child run's own kill event) every quarter second and ends the group through
  `procgroup.terminate` the moment it says yes. The observation carries `aborted`, exit 130 and
  the note `… was ended by the run's abort after Ns`; the run writes its own `aborted`
  close-out. Until 0.370.2 the wait did not look: the engine was SIGKILLed while it waited, and
  the command ran on with no deadline (a `shell` `sleep` reparented to PID 1, its status.json
  left `running`). `KILL_GRACE_S` stays shorter than `procgroup.TERM_GRACE_S` (30 s) on purpose:
  an engine killed while a SIGTERM-ignoring group is still inside its grace leaves that group's
  SIGKILL to the backstop `terminate` armed, so a stop during a model call is never made to wait
  out a grace sized to the disk. Lengthening the daemon's grace to "fix" the order would cost
  exactly that.
- **WHO aborted it** (`rsched/runs/abortmark.py`, F751): a signal carries no sender, so the close-out
  used to read "Run aborted by the user/daemon." — a disjunction attributing the stop to nobody
  (fau:20261016-125013, aborted at turn 0 while carrying six jobs forward). F480's breadcrumb
  pattern, one layer down: THE ACTOR SAYS WHO IT IS BEFORE IT SIGNALS, because afterwards there
  is no moment left in which to say it. Three carriers for the three kinds of door — a door
  outside the process (the run page's abort, a conversation's stop, a background task's cancel,
  `rsched abort`) writes `runs/<ts>/abort.json` `{actor, reason, ts, pid}` and then signals, all
  of them through the one shared sequence (`web/runs/abort.abort_with_fallback`); a signal
  handler inside the engine records what it knows (`abortmark.record_signal`) before raising the
  flag, the only witness for a stop no door wrote (a `systemctl restart`, whose control-group
  SIGTERM reaches engine and daemon in the same instant); and a parent's kill of a child sets
  that child's own `AbortEvent`, which carries the reason, since the kill never leaves the
  process. The engine resolves them in that order — parent, mark, signal record — and finishes
  "Run aborted by the user — aborted from the run page.", "… by the parent run — …", "… by a
  signal to the engine process — SIGTERM to the engine process.", or, when nothing was recorded,
  "Run aborted by an unrecorded signal (no actor left a record)." The status stays `aborted`, and
  the actor rides the finish event as `actor` + `cause` plus the health row's `cause`
  (`user_abort` · `parent_kill` · `signal_kill` · `unknown` — `deathcause.classify_cause`'s
  vocabulary), so "count the aborts by actor" is a filter rather than a read of result.md. The
  mark is PID-STAMPED, because a resume reuses the run dir: a mark naming another process is not
  about this leg and reads `unknown`.
  **HOW LONG it went unseen** rides both surfaces too, as `unseen_s` (F597): the door stamps its
  own moment in the mark and the engine resolves the abort at close-out, so the interval that
  made an abort unseen for 30-60 seconds unreproducible is now one subtraction in
  `abortmark._unseen_s`. Only a door that left a stamp has one — a signal handler writes no file
  and a parent's kill never leaves the process — and the field is DROPPED rather than filed as
  `0`, because nothing measured is not the same claim as "the engine saw it instantly". It is
  out of `Abort`'s equality on purpose: the class is one resolved attribution, and two aborts naming
  the same actor for the same reason are the same attribution however long each took to land.
- **Cancelling the one CALL that is running**, without ending the run (F586, decided as D160-C):
  `POST /api/runs/{id}/cancel-action` with the turn, which the web records as control.json
  `cancel_action` — the one intent in that file the engine reads MID-turn, because it is blocked
  inside the very call the cancel must stop and would otherwise apply it at a boundary reached
  only after that call had ended. `engine/loop/control.cancelled_for_turn` turns it into the
  `cancelled` callback `run_jailed` polls on the SAME quarter-second look as the abort check, so
  the hottest process runner in the system grows no second wait. It is KEYED BY TURN and that is
  the correctness: a bare flag is read by whichever call is in flight when the engine next looks,
  which for a cancel clicked as a long call ends is the NEXT call, one nobody asked to stop. A
  turn number the run has passed can never match again, so nothing has to clear the flag. The
  outcome is its own, never the deadline's: exit `CANCEL_EXIT` (125, positive so
  `callend.note_if_killed` does not file a `util_killed` health event for a human act), the
  observation flag `cancelled`, and a note saying a person stopped this call deliberately — a
  run told "timed out" sensibly retries, and retrying the call somebody just stopped is the one
  behaviour the feature exists to prevent. Cancel outranks abort outranks timeout when more than
  one is true at a single look. A cancelled call is no more a util failure than an aborted one:
  no reliability tick, no `usage` block, no repair route (`callend.ended_by_a_person`). The
  intervention also leaves its own transcript record, `action_cancelled` (written by
  `loop._observe` off that flag), because an observation says what the RUN was told while an
  audit afterwards needs to see that somebody outside it reached in — a cancelled call and a
  call that failed fast are otherwise indistinguishable in a record of outcomes. The control is
  the ✕ on the running action's row (`components/transcript/action-time.js`, which is where the two facts it
  needs already live: the view is live, and this call has not ended). It is offered only for
  `util` / `script` / `shell` — the kinds that run a jailed child the engine polls — and takes
  itself away the moment the observation lands, since its turn is then in the past and the
  endpoint keys by turn.

## Git writes (libgit.py, indexlock.py)

Every repo the instance versions — the library and each routine's own — is written through
`libgit`: `commit()` for one stage-and-commit, `writing()` for a multi-step write (the recipe
revert's `rm` + `checkout` + `commit`). Git takes `<gitdir>/index.lock` for every write of the
index. A process that dies holding it leaves the file behind; from then on every WRITE in
that repo fails while every read keeps working, so nothing notices. On 2026-09-30 the `/home` disk
stalled two I/O commands during the settings-patterns migration; the commits in `self-audit` and
`sprind` ran past their timeout. Both repos were left with an empty lock: the edits staged,
the record saying `failed: {}`, and every later autocommit in either repo bound to fail the same
silent way. Three rules close that, each where it happened:

- **A timeout TERMINATES git and never kills it outright.** Git deletes its lockfiles in its own
  SIGTERM handler and cannot after SIGKILL, which is what `subprocess.run` sends at its timeout.
  `libgit.git` runs git in its own process group; a call that outlives its timeout (30 s) is
  ended by `procgroup.terminate`: SIGTERM to the group, then SIGKILL only for what is still
  running `procgroup.TERM_GRACE_S` (30 s) later. The grace is sized to the disk: `/home` is a
  USB-attached SSD whose bridge aborts a stalled command at the 30 s SCSI timeout. A git blocked
  in that I/O runs its handler only once the I/O returns. The wait ends as soon as the group is
  empty, so it costs nothing unless a member outlives SIGTERM. It covers EVERY member of the
  group, not its leader alone, because `process.run_jailed` ends a timed-out util, script or
  `shell` command — and one whose run is aborted — through the same helper. There git is rarely
  the leader: under `uv run` → python → git the leader exits within milliseconds of SIGTERM, so
  a wait for it alone SIGKILLed git mid-cleanup (measured on the host: leader gone in 0.01 s, the
  grandchild's lock left).
- **A read never takes the index lock.** Every call runs with `GIT_OPTIONAL_LOCKS=0`, so a
  `git status` stops writing a refreshed index back: a reader can neither leave a lock behind
  nor make a concurrent writer fail on its live one. The hold check's `status` in the operator's
  own project repos (`engine/assists/predicates`) goes through `libgit.git` for the same reason.
- **A commit that does not land says so.** `commit()` returns a `Commit` — `committed`, `clean`
  (nothing to commit), `unversioned` (no repo), or `failed` with the step, git's own words and
  the index lock in the way — and files a failure as a `commit_failed` health event, which the
  blocked-work fold shows (docs/run-analytics.md). Clean and failed are told apart by what in
  the commit's scope still differs from HEAD once git has answered, never by parsing git's
  localized messages. `routines_home` — whose health stream hears about it — is a REQUIRED
  argument, so every call site decides; only install-time seeding and a repo's first commit pass
  None.

**A stale lock is removed automatically — only when PROVABLY stale** (`indexlock`). The other
choice was to leave every lock to a person behind a one-click remedy. It was rejected because
the person would judge with less than the code knows. Inside the container the code sees every
process that could hold the lock except a git run outside it, which the person clicking cannot
see either — and waiting costs a failed commit per run in that repo until someone looks. The
proof is four conditions, all required, checked while `writing()` holds the repo's commit lock:

1. the commit lock is held, so no cooperative writer (daemon, engine run, web layer, the
   library `git` util's `sync`) is between its `add` and its `commit`;
2. no git process visible here works in the repo — none has its working directory, a `-C`, a
   `--git-dir`, a `--work-tree` or a `GIT_DIR` inside it — and a git whose working directory
   cannot be read (another uid's) counts as one that does;
3. the lock is EMPTY. An interactive `git commit -a` writes the new index into its lock and
   keeps it while its editor is open, the one legitimate long hold; a lock with content is a
   person's to judge and is never removed here;
4. it is older than `indexlock.STALE_AFTER_S`, ten minutes: the margin for the holder no scan can
   see, a git on the host outside the container or over the sshfs mount from another machine.
   Each git call of an rsched commit ends within its timeout plus its grace, one minute.

A lock that fails any condition stays. The commit that met it fails visibly with the reason it
was kept; the next commit after the lock turns ten minutes old removes it. The removal
re-checks the file's inode, mtime and size, so a lock replaced after its inspection is never the
one deleted. A removal is filed as `git_lock_cleared` — a run of those is something killing git
mid-write (a stalling disk, the OOM killer, a container stopped mid-commit). A repo no rsched
commit writes — the scheduler's own checkout, a worktree a session made, a repo a routine's
script manages — is outside this path. A util, a script or a `shell` command that runs git there
is still terminated at its deadline, or when its run is aborted, rather than killed
(`run_jailed`) — and its SIGKILL still comes if the engine dies inside the grace (the backstop
`procgroup.terminate` arms). The library's `git` util holds itself to the same rule INSIDE that
deadline: each git call it makes leads a process group of its own and, past the call's own
timeout, is ended the `procgroup.terminate` way — SIGTERM to git, its hook and the hook's
children, SIGKILL 30 s later — while a SIGTERM the util itself receives is passed on to that
group. Its `subprocess.run` timeouts had SIGKILLed git, a lock-holding `commit -a` included. A
lock that a kill from elsewhere leaves is found by whoever next writes there, as before.

## Observing the daemon

The web process records its own slowness (0.332.0): a timing middleware in
`web/diagnostics/slow_requests.py` counts requests in flight and keeps the last 50 that exceeded
`SLOW_REQUEST_S` (2 s), each logged as a `slow request` WARNING, and `web/system/debug.py` serves `GET /api/debug/slow` (that ring) and
`GET /api/debug/threads` (every Python thread's stack, the in-flight count, and the two
thread pools) to the operator's primary token only. The two pools are reported together
because confusing them costs a diagnosis: anyio's limiter (40 tokens, its own default) runs
`def` handlers through starlette's `run_in_threadpool`, while every `asyncio.to_thread` call —
the run tails' polls, the machines' SSH, the endpoint probes, the `rmtree`s and registry scans
— runs on the loop's DEFAULT executor, which `web/live/ioload.py` installs as a named pool of
exactly `POOL_WORKERS` (32) threads (asyncio's own `min(32, cpu_count + 4)` would make the
live-stream ceiling derived from it depend on the host). `io_pool.queued` is the number of
those jobs waiting for a thread: non-zero means QUEUED, not slow. The live streams never reach the timing:
they are WebSockets, which an http middleware does not see.

Since F906 the slow row also says WHERE the seconds went, which the self-sample cannot: a stack
sample names the frame a worker was in, and the question left open was how the WHOLE wait was
spent. `web/diagnostics/phases.py` adds two pure-ASGI layers around the CSP and gzip middlewares —
`PhaseInner` added first (so it is innermost, stamping where the chain bottoms out) and
`PhaseOuter` added after them (it stamps the scope's arrival there, and wraps `send` to stamp the
first and last response bytes). Their
differences are three spans no single layer can measure: `pre_ms` (loop scheduling, the
thread-pool handoff and every middleware above the application), `app_ms` (routing, dependencies
and the handler body) and `send_ms` (serialization, compression and the write), with
`first_byte_ms` separating a slow encode from a slow write. The timing middleware sits outside
both and composes the row as the response starts, so a row has no `send_ms` and its `app_ms`
runs to the first byte. It carries the spans it knows plus
`dominant` — `pre`, `app` or `send` — because three numbers in a log line get averaged by a
reader into whatever they already believed. Pure ASGI rather than `BaseHTTPMiddleware` for two
reasons: only a raw `send` wrapper sees the response events at all, and a single layer cannot
measure the time taken to REACH itself. Both layers fail open — a stamp that cannot be written
leaves the phases absent and the response untouched — and neither reads a header, a cookie or a
query string, so the telemetry stays credential-free. What made it necessary: `/api/health/blocked`
records a 2,780 ms median over 834 server samples (2,550 ms over the 395 where it was the only
request in flight) while its whole server-side pipeline measures about 30 ms warm in process
against the live stream, so the wait is in neither the fold nor the handler.

Since F871 the daemon does not wait to be asked. When a request crosses the threshold and is
STILL in flight, `web/diagnostics/stall_watch.py` takes that same reading — `web/system/threadreport.py`, both
pools and every stack — from its own OS thread and writes it under
`<routines_home>/.control/slow-samples/`, with the existing durable `slow` row naming the file
(`sample <name>` at the end of its `detail`, after the `in_flight` count both of its regex
readers parse). A thread, not a loop callback: a blocked loop runs no callbacks, so anything
scheduled on it would sample a pool that had already drained — the 2026-09-12 misreading with a
timer attached. It is bounded because it fires on a process already in trouble: ONE snapshot per
stall (`SAMPLE_COOLDOWN_S`, 30 s — the measured failure is shared, three pairs of unrelated
endpoints finishing within 20 ms of each other, and every request waiting at that instant points
at the one snapshot), a ring of `SAMPLE_KEEP` (20) files, `FRAMES_PER_THREAD` frames per thread,
plus, since F1049, further readings of a request that is STILL waiting at a later threshold
(`ESCALATE_S`, 8 s and 32 s): one reading at the 2 s floor described second two of waits this
instance records at 32,990 ms and 44,300 ms, leaving 42 of those 44 seconds with no instrument
on them, so a handler profile could not attribute them however deep it went. The cadence is
`stall_snapshot.owed`, a pure function of how long the request has waited and the highest
threshold it was already read at, and a follow-up carries `follows: <the earlier file>` so two
stacks of one request join into a span rather than reading as two unrelated stalls. The
escalation is deliberately NOT gated by the cooldown — the first reading starts that clock and
the next rung falls well inside it — because the ladder bounds itself: at most one reading per
threshold per request, still one file for every request waiting at that instant,
and one watcher thread for the app that retires after `IDLE_TICKS` quiet ticks. What it exists
for is the case contention cannot explain: 33 of 79 server-side slow rows had `in_flight = 0`
and still took a median 2,700 ms (R3363), and that count can go no further by construction —
an http middleware never sees a websocket scope, so a 0 refutes HTTP queueing and says nothing
about open streams, engine work or pytest workers. The container also carries `SYS_PTRACE` so `py-spy dump` works inside it
(deploy/DOCKER.md). All of it exists because on 2026-09-12 every sync handler took 20-50 s for
an hour with one worker thread at 70% CPU, and the daemon could name neither the thread nor the
requests it had starved. It named them the same afternoon (0.334.0): the dashboard reloading five
endpoints on every bus event, one of them re-parsing every routine.yaml per request (a scan of
the routine files is memoized per file on its stat fingerprint since), and a trivial sync handler
queueing for a threadpool token. The
standing rule for the console follows from it: **a live refresh on a bus event fetches only what
that event can change** — routine cards and status — never config-shaped or expensive data. The
ring named the next one two days later (2026-09-14): `/api/questions`, fetched by five surfaces
per tab on every bus event and walking three catalogs from disk per call, at 10-20 in flight for
7-25 s each while three runs booted — now memoized per home with single-flight misses (0.340.0),
so the server-side half of the rule is: **a read model on a bus-event path is memoized on a stat
fingerprint of its sources**, and a burst of identical requests costs one compute.

