# Architecture reference

How routine-scheduler is put together, one subsystem at a time: which part owns what, the
contracts between the parts, and the reason for each. Read a section when your work reaches that
subsystem.

Three neighbours share the ground. `CLAUDE.md` holds the working conventions and commands,
[contracts](contracts.md) the long form of every contract and gotcha, and each larger subsystem
has a document of its own. This page gives such a subsystem a short account and a link.

## The system in one page

One **daemon** process schedules, serves the console and owns everything between runs. It starts
one **engine** process per run. The two share no memory: they talk through files in the routine's
directory, so either can die without corrupting the other.

```
 cron · trigger · one-shot · lane · click
        │
        ▼
   daemon (scheduler + runner + web)  ──spawns──▶  engine-run  (one process per run)
        │      ▲                                        │
        │      └── status.json, transcript.jsonl ◀──────┤ writes runs/<ts>/
        └── inbox/, control.json ──────────────────────▶│ reads at turn boundaries
                                                        │
                     model endpoint  ◀── completions ───┤
                     jailed util / script / shell ◀─────┘
```

- A **routine** is a directory: a recipe (`main.md` and `stages/`), a config (`routine.yaml`) and
  its state, in its own git repo.
- A **run** is one execution of it: a loop that asks the model for the next action, performs it
  and hands back the observation, until the model emits `finish`.
- The **workflow is the harness**. The model follows the recipe and acts only through JSON
  actions; an endpoint is a model transport. A second agent loop in the path is banned, because
  it would fight this one and hide the conversation from the transcript.
- The **disk is the source of truth**. There is no database: every list the console shows is
  derived from files, and every cache can be deleted.

## Packages

`src/rsched/` is 33 packages in one fixed order. A package imports only from the packages listed
before it; `tests/policy/test_layers.py` holds the order and fails on a new import that points upward
(the ones that still do are listed in `tests/policy/layers_known.json`, which only shrinks).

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
| `sandbox` | the Landlock jail, sealed paths, toolchain roots, the client of the virtual machine |
| `execution` | the one jailed-process seam and its environment, `shell`, routine scripts, util staging |
| `machines` | remote machines: access, mounts, privilege, the compute queue |
| `library` | rules, permission docs, patterns, playbooks, workflow patterns, seeds |
| `reminders` | reminder stores, matching, tallies |
| `items` | the maintenance-item index |
| `messages` | inbox, questions and answers, reports, proposals, proofs |
| `runs` | a run on disk: transcript, index, ledger, usage, retention, conversations |
| `scheduling` | fire times, triggers, one-shots, the global pause, run gates |
| `measures` | run overhead, frictions, run health, change evaluation |
| `setup` | the setup surface and its remedies |
| `settings` | the settings edit flow: fields, the judge, drafts, patch models and merge, `config_patch` checks |
| `lint` | the checks behind `rsched lint` and `validate` |
| `authoring` | what the system model writes: a routine from a pattern (recipe, description, scaffold), a new pattern, a playbook from a conversation |
| `playground` | the opt-in experimental retrieval layer of a flagged conversation |
| `engine` | the run loop, prompt, actions, observations, asks, children, finish, memory |
| `readmodels` | console-facing folds over the stores |
| `daemon` | the scheduler process: runner, reaping, watches, restart |
| `web` | the HTTP API and console host, routers by area |
| `cli` | the `rsched` command line |
| `api` | what a routine's script may import; no other package imports it |

The three largest packages are divided again:

| package | sub-packages |
|---|---|
| `engine` | `loop` (the turn loop, boot, resume, control signals) · `prompt` · `context` (compaction) · `models` (completion, failover, refusals) · `actions` · `observations` · `files` · `asks` · `assists` · `reminders` · `memory` · `goals` · `jobs` · `budgets` · `children` · `background` · `oversight` · `finish` |
| `daemon` | `managers` (triggers, one-shots) · `background` (detached tasks) · `reap` (runs a dead process left) · `watches` (backup, library, deadlines, …), beside the scheduler, runner and restart modules |
| `web` | `routines` · `conversations` · `runs` · `questions` · `pending` · `library` · `settings` · `connections` · `fleet` · `files` · `live` · `screens` · `control` · `diagnostics` · `system` |

The console under `static/` has its own folders. `index.html`, `app.js` (the shell and route table),
`sw.js`, the manifest and the icons stay at the root; a page's entry module is `page.js`. Only
`app.js` and the page itself import from a page's folder (`tests/console/test_static_folders.py`).

| folder | holds |
|---|---|
| `lib` | DOM, formatting, markdown and routing helpers |
| `data` | the API client, live streams, tracing, push, and the stores several pages read |
| `components/<concern>` | widgets more than one page uses, or the shell itself: `abilities`, `chrome`, `decisions`, `files`, `rail`, `screens`, `settings`, `transcript`, `ui` |
| `views/<page>` | one page and the parts only it uses; `views/routine/settings` is the routine page's Settings tab |
| `styles` | every stylesheet: `tokens.css` and `base.css` (the bare page and the global chrome), `primitives.css` (what every view is built from), then one per surface |
| `a2ui`, `fonts` | the A2UI renderer; the self-hosted faces |

The console's help page is this `docs/` directory: the daemon renders the guides to HTML at boot
(`src/rsched/web/system/guides.py`, whose `GUIDE_ORDER` sets their order) and
`static/views/help.js` frames them. The page holds no guide text of its own.

## How a run works (engine/)

### Boot to close-out

`engine/loop/runtime.py` (`run_routine`) is the entry: it loads the recipe, mounts the shares and
drives one `EngineLoop`. `engine/loop/boot.py` composes the opening messages, or replays the
transcript on a resume. `EngineLoop.run` (`engine/loop/loop.py`) then spells one turn out:

1. **Abort check.** A pending abort ends the run here.
2. **Budget check.** The first violation spends one reserved finish turn, so the model writes its
   own summary; only a second violation ends the run for it (`engine/loop/finishreserve.py`).
3. **Boundary.** Control signals are applied, user messages drained, finished children and
   background calls announced (`engine/loop/feeds.py`, `engine/loop/switches.py`).
4. **One valid reply.** `engine/models/completion.py` gets it, with up to three attempts for a
   reply that does not validate.
5. **Dispatch.** The reply's actions run in order and stop at the first failure; what did not run
   is named as not executed, with the reason (`engine/actions/chain.py`).
6. **Observation.** Each result is appended to the messages and to the transcript.

The loop repeats until a `finish` passes the finish gate. Every ending, whoever caused it, goes
through one close-out (`engine/finish/closeout.py`, `finish_run`): settle what is still running,
the review leg, the finish event, `result.md`, the ledger entry, the run-end hooks, the autocommit
and the final status.

A `finish` emitted while an undrained user message waits is deferred, and the message becomes the
next turn. Nobody has to resume a run to be heard.

### Actions

The model answers with JSON matching one flat schema (`engine/actions/actionschema.py`): a `say`,
a `kind` out of 33, and the fields that kind uses. The schema is flat because weak models and
grammar-constrained decoders handle one object with an enum better than a union.
`core/actionkinds.py` holds the kind names and the per-kind tables that lower packages read.

`engine/actions/validate.py` is the single authority on what a turn may do. Which kinds a run has
at all is settled once at construction (`engine/loop/construct.py`): the workflow's `tools:`
allowlist, intersected with the routine's capabilities. A workflow with `tools: []` gets only the
always-available kinds; one without the key gets all of them. The schema is projected from the
result, so a kind the run may not use is absent from it. `finish`, `report` and `list_models` are
always available.

A reply that fails validation is corrected inside the same turn with an error naming the field, or
the permission that would allow the call. `engine/actions/fieldshapes.py` first repairs the
lossless, evidently intended shapes, such as a number sent as a string. A capability refusal is
permanent for the run until a person grants it, so the first one is also recorded in an engine
note, and the model does not repeat the attempt (`engine/actions/rejectionmemo.py`). A turn that
spends all three attempts ends the leg; the leg that resumes it is shown those replies with their
refusals (`runs/rewind.py`) and answers a repeat of one as a repeat.

Dispatch goes through `engine/actions/route.py`, which passes the gates that must be asked at call
time, and `engine/actions/executor.py`, the table of effects. Some fields ride any action without
costing a turn: `note`, `role_swap`, `effort_swap`, `remind`, `remind_feedback`; and a file edit may carry
`then_script`, which runs one of the routine's scripts as soon as the change lands.

What the paths of a file action may reach is one rule for every kind:

- A run never writes `routine.yaml`, by filename, wherever it can write.
- It writes its own recipe (`main.md`, `stages/`, `tuning.yaml`) only with the `write_recipe`
  capability, or on a leg armed for one revision (`runs/revise.py`). A write root over the
  routine's own directory does not unlock it.
- It reads earlier runs as far as `capabilities.runs` allows (`permissions/rundepth.py`).
- Outside its own directory it overwrites, moves or deletes only what it has read in this run.

`sandbox/sealtable.py` is the one table of sealed paths. The action gate (`engine/files/seals.py`)
and the jail (`sandbox/ownseal.py`, `sandbox/rootseal.py`) both read it, so a script cannot write
a top-level entry an action may not.
See [sandboxing](sandboxing.md) and [rules and permissions](rules-permissions.md).

### The prompt

The system prompt is composed once, at boot, by `engine/prompt/composer.py`: the harness contract,
the action fields with an example, the recipe, the CAPABILITIES section and the state digest.

- **CAPABILITIES** names what is usable in this run: models and window, action kinds, permission
  notes, patterns a child may follow, and the util catalog by name and category. One util's usage
  is fetched on demand with `util name=list`.
- **The state digest** is what earlier runs left: phase, the newest entries of `state/` and
  `artifacts/` (at most 40 each), held rules by name, the last result, ledger entries, open and
  answered questions, inbox messages.
- **Rules are named, never inlined.** The run reads the prose with `read_rule` when it applies.

[Prompt anatomy](prompt-anatomy.md) documents every string the model sees, in order.

The message list is a **caching contract**: appended to, never edited, so a provider serves each
turn's prefix from its cache. Four things may rewrite it, each at the price of one cache miss:
compaction, the cleanup of a turn's own retry debris, the text-only fallback for a refused image,
and a rule unbind the user asked to erase.

`engine/prompt/segments.py` measures the prompt by section every turn. The run page draws the
measurement and opens each segment's text; none of it enters the prompt.

### Keeping the prompt inside the window

`engine/prompt/window.py` decides when the middle of the conversation goes;
`engine/context/compaction.py` does the work.

- **When.** At 60 % of the model's window, or 80 % once the provider has shown cache hits, since a
  rewrite then costs more than it saves. The first 6 and the last 24 messages always stay.
- **What replaces it.** A deterministic one-line-per-turn digest, at once. The middle itself is
  reorganised by a model into files under `runs/<ts>/history/`, in a background thread
  (`engine/loop/archival.py`), and an appended note says when they are ready. The run never waits,
  and the transcript keeps everything regardless.
- **The index is the engine's.** The model supplies each file's content and a line about it; the
  engine names the files and writes `INDEX.md`, so the index cannot point at a file that does not
  exist.
- **A warning first.** Once per run (per reply, in a conversation) the pass is deferred by one
  turn, so the run can save what it needs from the middle. It is skipped when the hard ceiling is
  the binding limit.
- **At a stage boundary** the run weighs a pass for its cost, whatever the size: what the later
  turns save against rewriting the prefix and the archival call (`engine/context/boundary.py`).

Three invariants keep the gate honest. Sizes are compared in **calibrated tokens**: the engine's
byte estimate is corrected by what the provider last reported, within a factor of 1 to 2, because
an uncalibrated estimate lets a prompt overrun the window. `maybe_compact` takes the **cap as an
argument** and applies no threshold of its own, so the caller's decision is the only one. And
`clamp_to_cap` runs after every decision, so a deferred pass still cannot exceed the window. A
provider's own overflow refusal is the last net (`engine/models/overflow.py`).

### Phases

The stage modules are the phases. `library/stages.py` derives the diagram from `stages/*.md`, in
the order `main.md` states. The engine tracks position from the run's own reads: reading
`stages/<name>.md` moves the phase, which is stamped on every action event and into `status.json`.
The run does no bookkeeping for it. `state/phase.json` is the recipe's private cursor; it is shown
in the digest and does not drive the diagram.

`readmodels/run_view/phases.py` folds the same stamps into turns, tokens, cost and time per phase.

### Memory and recall

| store | written by | read by the run |
|---|---|---|
| `runs/<ts>/history/` | the compaction archive | `read_file`; an observation may name one relevant file (`engine/memory/recall.py`) |
| `.memory/` | the run, through `memory_write` only; the engine owns `INDEX.md` | `memory_read` by name |
| earlier runs' transcripts | the engine | `memory_read` with search words (`engine/memory/runsearch.py`, a local full-text index) |
| `LEDGER.md` | the engine, one entry per finished run | the state digest |
| `state/notes.md` | the `note` side field | the next digest shows its tail |

The **review leg** (`engine/finish/reviewleg.py`) curates `.memory/` after the finish. It runs only
when the run's own record gives a reason: failed or refused actions, a hold, a repeat, a person
writing in, a partial ending, or notes that long went unread. It has at most 6 turns and 5
minutes, holds only `memory_read`, `memory_write`, `read_file` and `finish`, and its failure costs
the run nothing. `review_leg` in `config.yaml` switches it for the instance.

### Hooks: reminders, rule assists, engine guards

A hook puts a sentence in front of the model at the moment it matters. Every such moment is one of
12 **points** in `engine/assists/points.py`, which states per point what may happen there, how it
reaches the model, who fires there and from which seam.

| mechanism | who writes it | where it lives |
|---|---|---|
| consequence reminder | a run, after an action had an effect it did not want | `state/reminders.json`, or the library's `reminders/` once approved ([reminders](reminders.md)) |
| rule assist | a library rule's `assists:` frontmatter | `library/assists.py` ([rule assists](rule-assists.md)) |
| engine guard | the engine | the finish gate's rungs, `engine/finish/rungs.py` |

Only two points can change what runs. At `pre-action` the action is **held**: it does not run, the
model reads the caution and decides again, and sending the same action again confirms it. At
`pre-finalize` a finish is deferred. Everywhere else a hook only informs. A predicate that raises
counts as not fired, because a hook may not cost a run its turn.

A rule assist may also have the engine perform one action itself, such as running a script, at a turn
boundary and without a model turn (`engine/actions/perform.py`,
[rule assists](rule-assists.md#an-action-the-engine-performs)).

Each hold and assist fires once per **guard scope**: a routine's whole run, or one reply of a
conversation. `engine/loop/guardscope.py` rebuilds what has fired from the transcript, so a resume
does not repeat it.

Two commands try a change against runs that already happened, without touching them:
`rsched gate-replay` for reminder patterns, stage exit checks and assists, and `rsched rule-replay`
for a rule's text.

### Finishing: what done means

Four questions, each with one owner:

| question | owner | where |
|---|---|---|
| What does one run leave behind? | the recipe | `## Done when` in `main.md` (`library/donewhen.py`) |
| What did a person ask of this run? | that person, in their own words | goals (`engine/goals/goals.py`), each quoting them |
| When is the routine finished for good? | the operator | `state/finish-line.json` (`runs/finishline.py`) |
| What must a run never do? | permissions, rules, reminders | held before the action; the rest is the recipe's `## Never` |

A budget answers none of them. It is a backstop against a runaway, never a pace.

A main finish carries an `accounting` field: one entry per Done-when line (`met`, `unmet` or
`not due`, with the evidence) and one per open finish-line outcome. The **finish gate**
(`engine/finish/gate.py`) walks its rungs in order and defers a finish that leaves an account
missing, a due job without a checkpoint or a message unread, or that claims an action the run never
took. If the gate
itself breaks, the run finishes on its own summary and the failure is filed: the summary is the
one part of a run that must survive.

A run started by hand with a one-line brief (`runs/brief.py`) answers for that brief instead of
the Done-when lines. In a conversation, goals outlive a reply until one declares itself final.

**Retirement.** When every outcome of the finish line is reached, or its `until` date has passed,
the routine stops firing. That is derived (`registry.RoutineInfo.retired`); no config changes. One
card on the Decisions page offers to make it permanent (`runs/retirement.py`).

**Recipe revisions.** Every finishing routine run is asked whether its recipe should change. A
`RECIPE REVISION:` line in its summary becomes one card; approving it reopens that run for a
narrow leg that can edit the recipe and nothing else. See [revise recipe](revise-recipe.md).

### Checking the claims

The accounting proves that a run answered for each line. Whether the answer is true is asked once,
by a second model call (`engine/finish/verifier.py`) on the `tool_call` role, which reads each
`met` against the run's own record.

- **It fails open.** An unavailable judge, an unreadable answer or a doubt accepts the claim. A
  judge that blocks on doubt would strand finished work over evidence it was not shown.
- **It challenges a line once.** The run may cite its evidence and repeat the claim, and then the
  claim stands, recorded as disputed. Otherwise two stubborn models would argue until the budget
  is gone.

The judge is measured on its own past objections, labelled by a person on the Stats page
(`rsched judge-evals`, `measures/judgeevals.py`). A model that has not passed there is named by
`rsched validate`.

### Resuming

A run is resumed by replaying its transcript into the message list (`engine/loop/history.py`),
with a fresh budget window and cumulative usage. `max_turns` therefore limits one window, and
`max_total_turns` the whole run (three times `max_turns` unless set).

An action whose process died before its observation was written has an **unknown outcome**. The
resumed leg is told so, and to check the effect before repeating it
(`engine/loop/unknownoutcome.py`); otherwise it would send the same mail twice.

The model, the deliberation level and the rule bindings of a live run change through
`runs/<ts>/control.json`, which the engine reads at a turn boundary. A model written there after a
run died takes effect on its resume.

### Oversight

A routine may put a second run over its own: `ladder:` in `routine.yaml`, off by default
(`engine/oversight/`). At an interval, or when a person asks for it, the engine holds the
run and starts an oversight child that reads it and sends back one directive. `rung_height` (3) limits how many levels may
stack. The overseer uses the `supervisor` role, or the routine's `main` when that is unset. The
interval lives in `tuning.yaml` as `ladder_turn_interval` (50 turns).

## Endpoints (endpoints/): transports, not agents

An endpoint performs one stateless completion (`endpoints/base.py`, `ChatEndpoint.complete`). It
runs no loop, holds no session and knows no tool but the action schema.

| kind | speaks | schema | cache |
|---|---|---|---|
| `openai` | any OpenAI-compatible API: OpenRouter, vLLM, a gateway | `json_schema`, or `none` | the provider's own prefix cache |
| `anthropic` | the Messages API, direct or through a gateway | one action tool | explicit breakpoints on conversation turns |

A request that a provider refuses over an optional field is sent again without that field.
Subscription logins and their quotas belong to the gateway in front of an endpoint
([model gateway](model-gateway.md)); this product knows only the transport. The cost is that an
expired login gives no warning here: it shows as the calls that fail.

**The model catalog** (`models:` in `config.yaml`) binds a name to an endpoint and a provider model
id, with that model's window, output cap, modalities and `fallbacks`. Limits nobody set are
discovered from the provider and belong to the route, not the model
(`endpoints/catalog/limits.py`). Reasoning effort is not a catalog attribute; it is chosen where
the model is used.

**Roles** connect a routine to the catalog. `models:` in `routine.yaml` maps a role to a name:

| role | used for | when unset |
|---|---|---|
| `main` | the loop, and every child by default | the server's `system_model` |
| `tool_call` | mechanical calls: the claim check, a `role_swap`, and archival unless the instance names a `compaction_model` | `system_tool_call_model`, then `system_model` |
| `uncensored` | a request the main model refused; `off` switches referral off for the routine | `system_uncensored_model`; with none, refusals are not referred |
| `supervisor` | the oversight child | the routine's `main` |
| `decision`, `decision_media` | typed questions to a decision model | the instance's decision defaults |

**Failover** (`endpoints/failover.py`). A hard failure puts that endpoint and model on a
five-minute cooldown, and the turn moves down the `fallbacks` chain. The chain is followed
transitively, breadth first. The switch is logged as an `error` event, and each turn's usage names
the model that served it. With no usable member left, a provider's 5xx is waited out for up to five
minutes before the run fails (`engine/models/outage.py`). A chain whose members share a host or a credential is not a fallback;
`rsched validate` says so.

**The engine's own calls** (a decomposition, a title, a refusal check) go through one route,
`endpoints/subcall.py`, which treats an empty reply as an error. A run's turns keep
`engine/models/completion.py`.

**Media.** `endpoints/media_types.py` is the one allowlist of image, PDF, audio and video types. A
file rides natively only when the model's catalog entry and the wire both carry it. An image falls
back to the `vision` util; audio and video have no fallback and are refused with the reason.

Decision models are a separate catalog and a separate contract: evidence and typed questions in,
probabilities out ([decision models](decision-models.md)). Setup, credentials, degradation and
refusal handling are in [endpoints](endpoints.md); what a run costs, and whether its cache works,
in [run analytics](run-analytics.md).

## OAuth connections (connections/)

A connection lets a routine act on a third-party account. It is a binding, like a model: the
`connections:` map in `routine.yaml` is the whole grant, and no run changes it.

Consent and refresh happen in the daemon, because consent needs a browser and refresh writes the
token store. A run only reads a short-lived access token, and a util receives it only when the
routine binds the connection and the util declares the variable. A connection whose refresh is
rejected is marked for sign-in again under Settings → Connections. See
[OAuth connections](oauth-connections.md).

## Secrets: two scopes (secrets/store.py)

| store | holds | who sees a name |
|---|---|---|
| `secrets.env`, beside `config.yaml` | instance-wide credentials | a routine that was granted `secret:<NAME>` |
| `secrets.d/<slug>.env` | one routine's or conversation's own | that owner alone; it shadows a central name |

Values are write-only in the console, and never appear in a response. A util or script receives
only the names it declares; an undeclared store key is scrubbed even from the environment it would
have inherited. Captured output is redacted of the injected values. Both stores sit under the
config directory, never in a routine's directory, because that one is committed and pushed.
Archiving a routine drops its store, so a reused slug inherits nothing.

## Remote machines (rsched/machines/)

A machine is an SSH host a routine may use. The catalog (`machines:` in `config.yaml`) is the
operator's; the list in `routine.yaml` is the grant. The private key lives in Secrets, named by the
catalog entry's `key_var`, and host keys are pinned.

- **Compute** goes through the `remote` util, which reaches only the machines the routine is
  bound to, with detached jobs for long work.
- **Files** can be mounted: an entry with `share` appears at `<routine>/mnt/<name>/` for the run.
  The engine mounts it, so the key never enters a util, and a share that did not come up is named
  as not mounted rather than shown empty.
- **An exclusive machine's compute is queued**, not locked. The truth is on the box, and a box
  that cannot be read is unknown, never free.

See [remote machines](remote-machines.md).

## Routines on disk

A routine directory (`~/routines/<slug>`) owns its recipe. Library text is materialized into it at
creation, and a run follows its own copy.

| path | what | written by |
|---|---|---|
| `routine.yaml` | the config: schedule, models, permissions, capabilities, budgets, roots, rules, triggers, outcome | creation, then the web layer only |
| `tuning.yaml` | behaviour knobs: `deliberation`, `ladder_turn_interval`, `oversight_turns` | the web layer, or a run with `write_recipe` |
| `main.md`, `stages/` | the recipe | creation, a person, or a run with `write_recipe` |
| `scripts/` | the routine's own helper scripts | the run, or a person |
| `state/` | what the next run needs | the run, except its sealed files |
| `artifacts/`, `reports/`, `output/` | deliverables, shown in the console | the run |
| `.memory/` | memory notes | the memory actions; the engine owns `INDEX.md` |
| `LEDGER.md`, `.ledger/` | one entry per finished run; past 32 KB the oldest move to one file per month | the engine |
| `jobs/<id>/`, `.jobs/jobs.json` | standing jobs, with `capabilities.jobs: on` | the `job` action |
| `inbox/` | messages and answers for the next run | the daemon and the web layer |
| `questions/pending/` | open decisions | the engine |
| `runs/<ts>/` | transcript, status, result, history, children | that run's engine |
| `.util_outputs/`, `.doc_cache/` | output too large for its observation; converted documents | the engine |
| `.exchange/` | what the engine and one command hand each other, gone when the command ends | both |

Beside the routines, each home holds `.scratch/<token>/`: one run's temporary files, its commands'
`TMPDIR`, removed after the run ([sandboxing](sandboxing.md)). A command that fills the home's disk
under its free-space floor is ended (`core/diskfloor.py`), and a routine that holds more than its bar
is named to the operator (`daemon/watches/data_held.py`).

**Config and recipe are different authorities.** `routine.yaml` is the operator's and no run
writes it. The file is the boundary: a knob a run may tune lives in `tuning.yaml`. An unknown key
is reported and dropped, never applied.

**Budgets** (`budgets:`):

| key | default | limits |
|---|---|---|
| `max_turns` | 60 | one window; a resume opens a new one |
| `max_total_turns` | 3 × `max_turns` | the run across all windows |
| `max_wall_clock_min` | 45 | one window |
| `max_total_tokens` | -1 | one window |
| `max_cost` | -1 | dollars: as billed where the provider reports it, else at list price |
| `max_child_runs` | 8 | children started |
| `max_child_depth` | 2 | nesting |
| `ask_timeout_min` | 480 | the wait for a blocking answer |

`-1` means unlimited. One primitive (`engine/budgets/ledger.py`) serves a run, a reply and a
child's slice.

The engine checks a budget between two turns, so a run held INSIDE a step checks none. The daemon
watches for that from outside (`daemon/watches/stuck.py`): every step writes a line somewhere in the
run's tree, and a run that wrote nothing for its step's own time limit plus 15 minutes, or for an
hour in a step without one, is ended as failed with the cause `stalled`. Its lane goes on, its unread
messages wait for the next run, and nothing starts it again by itself. A run that waits for a person,
or is paused, is never ended.

**Scripts** (`execution/scripts.py`) are tooling for steps that need no judgment; the recipe stays
the one interpreter of the task. A script runs in the run's own jail and gets the secrets, the
network and the utils its header declares, and nothing else. It cannot call a model. One that
declares dependencies gets a venv at `scripts/.venv`. One that declares `uses: rsched-api` may import
`rsched.api`, the only part of the scheduler offered to scripts. See [authoring](authoring.md).

**Large output and documents.** A util's output is captured up to 1 MB, and its head goes into the
observation. Whatever was cut is saved in full under `.util_outputs/`, and the observation names
the path. `read_file` converts a PDF or an Office document to Markdown through the `doc-read` util
and caches it by content hash (`engine/files/docread.py`). It names the pages it converted and any
page without a text layer; a scan is reported, never silently recognised.

**The autocommit.** The engine commits the directory when a run ends (`engine/finish/autocommit.py`),
so a run never uses git for it. `runs/` and the engine's stores are ignored, and a file of 20 MiB or
more is left out and reported, because the repo is mirrored and pushed.

**Recipe versions.** Each run records the recipe commit it ran on (`library/recipe_versions.py`).
Recipe health compares the runs before and after a change, and a person can revert the recipe from
the routine's development view, or undo one run's commits from the run page (`runs/undo.py`), which
never touches `state/`. See [run analytics](run-analytics.md).

**Creation.** A routine starts from a conversation. The agent settles with the person what each
run produces, what done means and which pattern fits, and then `create_routine` drafts, previews
and, once approved, builds through `authoring/scaffold.py`. A run with nobody to ask files the same
design as a proposal on the Decisions page. The web layer materializes an accepted proposal; the
engine never edits an existing routine's config.

## Child runs and background work

Four mechanisms, often confused because each can be called "background":

| mechanism | context | lives as long as | use it for |
|---|---|---|---|
| child run (`child`) | its own, from a brief | the parent run or reply | a separable piece of work |
| background call (`background: true`) | the run's own | the run | one slow read, fetch or command |
| detached task (`detach`) | its own process and directory | itself | work that must outlive a conversation reply |
| branch | a copy of the conversation | itself | a second line of discussion |

**A child run** (`engine/children/child.py`) has its own directory under `runs/<ts>/sub/<n>/`, a
slice of the parent's budget, and a recipe from a workflow pattern. `mode` is `parallel` (the
parent keeps working) or `sequential` (the parent waits); at most four run at once. It never writes into its parent's directory: it
hands back its summary and whatever it wrote to its own `artifacts/`, which the engine copies to
`artifacts/from-sub-<n>/` and names. Two concurrent children in one writable directory would be a
race; a declared hand-back is not. Children are threads and end with the parent. See
[child runs](child-runs.md).

**A background call** ends its turn at once, and the result arrives at a later turn boundary. Only
reads, fetches and commands may be deferred, never a file, memory, util or rule write, so no later
action reads a state that is not there yet. A deferred command that writes files itself is the one
case the engine cannot see; its order is the run's to keep. `kill` with the handle stops a util, script or command; for a read it only
stops the delivery.

**A detached task** is started by the daemon's `DetachedManager` in a home of its own
(`background_home`) and delivers its artifacts and a message to the conversation that asked. See
[background tasks](background-tasks.md).

`report` to `parent` or `child:<label>` sends a line along the run tree, delivered at the other
run's next turn (`engine/children/runtree.py`).

## Messages, questions and reports

Everything that reaches a run from outside is a file in its `inbox/`, with one writer per shape:
`inbox.file_message` for messages and `messages/answerfile.py` for answers. A message's `via` is
its delivery policy, from a closed set (`messages/channels.py`): it decides whether a live run
takes the message at its next turn or the next run reads it, and whether a person wrote it.

**Questions.** `ask_user` files one or several decision records in `questions/pending/`. The mode
says whether the run waits, the class whether it could work without the answer
(`messages/askclass.py`). A blocking ask that times out continues on its stated default and stays
open. An ask may carry an access request, settled as allow or deny, now or forever, or a
`config_patch` the person applies with one click. Answering a question never applies its patch. The
Decisions page, the run page and the conversation show the same record. See
[rules and permissions](rules-permissions.md).

**Reports.** `report` is the one channel for work that is not the run's own. An addressed report
waits in the target's inbox and starts no run; one without a target goes to triage. Reports are
tracked until closed. See [messages](messages.md) and [items](items.md).

**The hook stream.** `.control/hooks.jsonl` is one append-only record of everything that waits to
be delivered: reports, reminders, injections, run-tree messages, items and one-shots
(`rsched/hooks`). For a report it is the source, and `.control/reports.jsonl` is its projection for
readers outside the engine. For a reminder or an injection the owning store writes first and is
mirrored here. For a one-shot the request file stays the source, because consuming it is what
guarantees a single fire. A row's lifecycle is a later row, never an edit, so a reader folds the
stream before it orders anything (`readmodels/hook_activity.py`).

### Decisions as A2UI surfaces

The console draws its own decision controls through A2UI, the open protocol for declared UI. A
surface is data: a composer turns a decision record into an envelope, and the renderer in
`static/a2ui/` draws it. It is plain ES modules, with no build step.

| part | modules |
|---|---|
| protocol state, expressions, functions | `surface.js`, `expr.js`, `functions.js` |
| the walk and the choice of catalog | `render.js` |
| the Basic Catalog's components | `widgets-layout.js`, `widgets-input.js` |
| the console's own components | `widgets-answer.js` |

- **A surface posts nothing.** Each gesture is an event, and the card that hosts the surface makes
  the request, so an answer still has one route and one writer. The composers sit beside their
  hosts: `components/decisions/answer-surface.js`, `components/decisions/proposal-surface.js`,
  `views/decisions/settled-surface.js`.
- **A component names its catalog.** One that resolves to no registered catalog is refused, never
  drawn as a guess.
- **The console's catalog is private.** Its `HostSlot` mounts a node the console owns, for a field
  that must survive a repaint, so no model is told its id.
- **An agent reads the same record** as an envelope from `GET /api/questions/{qid}/a2ui`
  (`web/questions/a2ui.py`).
- `static/a2ui/scheduler-catalog.json` declares three further components for agents: a run
  transcript, a diff and a gate verdict. No renderer registers them, so a surface that names one
  is refused.

## Conversations (interactive sessions)

A conversation is a routine-shaped directory under its own home (`conversations_home`), without a
schedule and without git. It runs on the same engine, with the `converse` workflow.

- **One reply, one finish.** Each reply ends in an authored finish whose summary is the chat
  message. The next message resumes the same run with fresh budgets and fresh once-only guards.
- **No ceiling by default.** All budgets are unlimited. A reply ends where the work reaches a
  handover point, and what the person asked for is kept as goals.
- **The spine is emergent**: a plan the run writes and revises (`state/plan.md`), shown at the top
  of every later reply, where a routine has compiled stages.
- **Slash commands** run an action directly, through the same gates as the model's own, and cost
  no model turn.
- **Replies have slots of their own** (three), so scheduled runs cannot queue a chat.
- **A rewind restores files too.** Each reply's close-out snapshots `artifacts/`
  (`runs/artifact_snapshots.py`), because a conversation has no git history to return to. An
  unchanged file is stored once across the snapshots that hold it.

A conversation can be branched at a turn, seeded from a playbook, or saved as one. See
[conversations](conversations.md) and [playbooks](playbooks.md).

Files a run produced are shown in the console from blob URLs. A type that can carry script opens
only in a sandboxed frame with an opaque origin (`components/files/blob-tab.js`,
`components/files/live-frame.js`): on the console's own origin it could use the operator's token.

## Libraries & seeds

One git repo (`libraries_home`, by default `~/.local/share/routine-scheduler-libraries`) holds
what routines share. The repository seeds it from `library-seed/` and `util-seed/`.

| kind | is | a routine |
|---|---|---|
| `workflows/` | Python files that depict a control flow; parsed, never run | is built from one at creation |
| `rules/` | general conduct, one copy each | holds slugs, and reads the prose when it applies |
| `permissions/` | conduct notes that name the capabilities they presume | holds docs; its `capabilities:` are what is enforced |
| `patterns/` | settings for a kind of work | is read against one, as a reference and never a layer |
| `playbooks/` | reusable conversation briefs | (seeds a conversation) |
| `reminders/` | approved consequence reminders | gets the universal ones, and those it lists |
| `utils/` | PEP 723 scripts, run through the `gu` dispatcher | calls them with the `util` action |

**Rules** are bound by the user and revised in the library, so a revision reaches every holder at
its next run. There are 28 shipped rules; `DEFAULT_RULES` names the seven a routine starts with
when its workflow names none. `write_rule` needs a permission and an approval, and no action
removes a rule, because that would silently unbind every holder.

**Permissions** have two layers. The doc tells the run how to behave, and `capabilities:` in
`routine.yaml` is what the engine enforces, so a doc without its capability grants nothing. See
[rules and permissions](rules-permissions.md) and [patterns](patterns.md).

**Workflow patterns** become the routine's own markdown at creation (`authoring/decompose.py`). A
pattern's contract names only the task: asking a run to keep its own record is refused
(`library/taskcontract.py`), because the engine keeps it.

**Utils** are the way a routine runs code. A docstring header declares the summary, usage, tags,
secrets, network and file needs, and that header decides what the subprocess gets. `write_util`
checks the header and runs `--selftest` on a staged copy before the live script is replaced
(`execution/utils_stage.py`). A util a person deleted is not written again without their yes. Every
util runs in a Landlock jail limited to the run's roots and the util's own declarations
([sandboxing](sandboxing.md)), on the host or, for a routine set so, in
[the instance's virtual machine](machine.md).

**Seeding is add-only** (`library/seed_sync.py`). At boot the daemon installs what the live library
lacks. It never overwrites a document, because every one is the operator's to edit, and never
brings back one the git history shows was deleted. Curated reminders are installed only into a store
that holds none, because each holds actions in every routine it reaches. A seed whose text must
change on a live instance takes a one-shot migration. A live copy whose machine-read keys differ from
its seed is reported (`library/seed_declarations.py`) — by their wiring, not their words: an assist's
`line` is the model-facing sentence, which the seed keeps free of any instance's names, so it counts
as drift only when the live copy has lost it.

The Library page edits every kind but settings patterns, which are created and deleted, never
changed under their followers. It refuses to delete a permission doc or the `converse` workflow,
which every conversation needs.

**The off-box mirror.** The `instance-export` util copies the instance into the library repo:
routines without `runs/`, and the config with its credentials redacted. A file that contains a
credential the instance stores is withheld and reported by name, never published in altered form.
The jail hides the credential stores from the util, so the daemon answers two questions for it, and
neither answer contains a value:

- `GET /api/credential-names` lists the stored names.
- `GET /api/credential-screen` opens the named files itself and says whether each carries a stored
  value, with the hash of the bytes it read. It says `clean` only after comparing the whole file
  against every source; everything else is `unknown` (`redaction/filescreen.py`).

## Ownership, concurrency, restart (daemon/)

### Who writes what

| owner | writes |
|---|---|
| engine process | its `runs/<ts>/`, including `status.json`, and the run-end commit |
| daemon | `inbox/` deliveries, the close-out of runs whose process died, retention, the spools and ledgers in `.control/` |
| web layer | `routine.yaml` and every other config, answers, accepted proposals |

Shared files are written atomically (`core/paths.py`). While a run is active, a config edit from
the routine page is held and applied when the run ends (`web/routines/drains.py`); a conversation's
settings change live.

### What starts a run

Only the schedule, a configured trigger or one-shot, or a person's click. Every new run goes through
`Runner.fire` (`daemon/runner.py`), and `Runner.fire_blocker` is the one place that refuses and says
why: the routine is disabled, the daemon is draining, a run is already active, or `models.main`
names a model the catalog does not have.

The scheduler (`daemon/scheduler.py`) ticks every few seconds:

- **Cron.** `scheduling/firetimes.py` computes every fire instant. A fixed time that the end of
  daylight saving repeats fires once.
- **Lanes** fire several routines in order on one clock (`fleet/lanes.py`,
  `daemon/lane_chains.py`). A routine is in at most one lane, and a scheduled lane replaces its
  members' own crons. See [lanes and tags](lanes-tags.md).
- **Triggers** are recorded by the webhook route and fired by the daemon, coalesced and
  rate-limited. See [triggers](triggers.md).
- **One-shots** fire once and are consumed. See [schedule once](schedule-once.md).
- **Run gates** let a fire end before the model is asked, when it is known that there is no work.
  See [run gates](run-gates.md).

A missed fire is skipped. There is no catch-up, whatever made it miss; the skip is recorded
(`daemon/missed_fires.py`). The global pause (`scheduling/pause.py`) stops everything that starts
by itself.

Runs draw from three pools: `max_concurrent_runs` for routines, three slots for conversations, two
for detached tasks. A run that waits for a person gives its slot back.

The engine is a fresh interpreter that inherits nothing. `daemon/engine_process.py` names the
config and the homes it must resolve to, and `engine-run` refuses to start when they disagree. A
default would let a test's daemon run against the production instance. It works in the routine's
directory and imports nothing from it (docs/sandboxing.md, "The engine's own imports"). For a
routine's run it splits in two, a guard and the engine: the guard ends every process the run
leaves running (docs/sandboxing.md, "What a command leaves running").

**Shared stores** are the other way routines work together: a directory under
`.control/group-stores/`, shared by whoever lists it among their write roots, with a `notes/`
folder for short messages between the sharers (`fleet/sharedstores.py`). The directory name is
frozen, since routines cite these paths in their own notes.

### Changing config

Every config change passes one validated writer in the web layer. A run can only propose, as a
`config_patch` on a question. Four targets exist, each with its own list of permitted keys: a
routine, a conversation, the instance (`{"server": …}`) and one row of the model catalog
(`{"model_row": …}`). Whatever holds a credential is on none of them. The check runs when the
question is filed, and again when it is applied (`settings/config_bridge.py`).

`settings/configflow.py` declares for each field whether a live run adopts it. `budgets`,
`deliberation`, `grants` and `root_check` are live; everything else takes effect at the next run.
A run in progress is told about either kind. The `config_confirm` dial may let a routine's own
proposals apply without a click; sealed fields, other routines and the instance never do. See
[patterns](patterns.md).

### Read models

The catalog and run index (`runs/registry.py`) and everything in `readmodels/` are derived from
files on each lookup, memoized on the files' stat fingerprints, and computed once for a burst of
identical requests (`core/memo.py`). A read model never writes a source. On an event path it must be
memoized, and a live refresh fetches only what the event can change; otherwise every open tab
costs a full scan per event.

`readmodels/search/` keeps a full-text index of the prose in both homes, and never of config, state
or tool output ([search](search.md)). `readmodels/attention.py` picks what a person needs from a
finished run, and `readmodels/decisions/` holds what waits on one.

The health stream (`.control/health-events.jsonl`) has one writer and one parser. Its blocked-work
fold (`GET /api/health/blocked`) shows the 22 events that mean WORK THAT WAS DUE DID NOT HAPPEN:

| area | events |
|---|---|
| fires | `fire_refused`, `lane_fire_refused`, `fire_paused`, `lane_fire_paused`, `fire_missed`, `lane_fire_missed`, `oneshot_skipped`, `lane_chain_stopped`, `lane_chain_member_skipped`, `scheduler_tick_error` |
| runs | `finish_gate_failed`, `commit_failed`, `model_chain_exhausted`, `process_overhead_high` |
| people and items | `answer_undelivered`, `item_dropped_live`, `obligation_overdue` |
| the instance | `backup_stale`, `migration_due_soon`, `migration_expired`, `postdeploy_failed` |
| the disk | `data_heavy` |

They are collected there because none of them shows on a run page. Seven of them only a person can
clear, and those count in the rail's badge (`readmodels/health/operator_blocks.py`).

### API access

There are two bearer tokens in `config.yaml`. `token` is the operator's and authorizes everything.
`routine_token` may only read: a util that declares `RSCHED_API_TOKEN` gets this one, together with
`RSCHED_ROUTINE`, which says who is calling. Mutations answer it with 403 and point at
`config_patch`.

Reading is limited too, so that the API does not show a run what its jail hides.
`ROUTINE_TOKEN_DENIED_READS` (`web/auth.py`) refuses the host's directories, the daemon's internals,
settings, search, secret names, the hook stream, the judge's cases, and the
virtual machine (`web/machine/`) with its screens.

What carries no bearer token proves itself another way, apart from the static files, which hold
nothing private. The webhook ingest and the OAuth callback carry an unguessable value of their own.
A relayed screen opens with a pass. A live stream (`web/live/streams.py`) is a WebSocket opened with
a single-use ticket. It is a WebSocket because a browser keeps about six HTTP connections per origin,
and an event stream would hold one for its whole life. The server caps the open sockets, since each
one polls (`web/live/ioload.py`).

Every HTTP response carries `object-src 'none'; frame-ancestors 'self'` (`web/middleware.py`). The
policy sets no `script-src`: a blob document inherits it, and the sandboxed frame already isolates
an artifact's scripts. Every file the web layer serves is checked for containment on the open
descriptor (`web/files/containment.py`), because a path checked before the open can be swapped.

### Stopping a run or a call

An abort names one run, by id and home. The daemon signals the engine's process group: SIGTERM,
then SIGKILL after 10 seconds. The engine ends its jailed command at once and closes the run out
itself. A model call in progress is not interrupted. Whoever stops a run records it first
(`runs/abortmark.py`), because a signal does not say who sent it, and the finish names the actor.

One running util, script or command can be cancelled without ending the run. The request names its
turn, so it can never hit the next call, and the observation says that a person stopped it, so the
model does not take it for a timeout and retry.

### Restarts

**Asked for by the instance.** The file `.control/restart.request` is the whole request. Scheduling
goes on normally. Once nothing has been active for 10 seconds the daemon exits, and the supervisor
starts it again on the new code (`daemon/restart.py`). It never ends a run, and waits without a
deadline for one that waits on a person.

**From outside.** A container replacement does not wait. `rsched drain` before it pauses scheduling
and waits for the runs; after it, `rsched drain --resume` lifts that pause and `rsched postdeploy`
checks that the right version is up and healthy. A run that a deliberate restart cut is resumed at boot, at most three times
(`daemon/reap/resume.py`). A crash or an out-of-memory kill resumes nothing, because its cause may
still be there. A run without a recorded cause is told apart by whether its container was
replaced (`daemon/reap/orphan_cause.py`).

`docker compose up -d` does not reload code. The deployment itself is described in
`deploy/DOCKER.md`.

## Git writes (libgit.py, ownview.py, indexlock.py)

Every repo the instance versions, the library and each routine's own, is written through
`git/libgit.py`: `commit()` for one commit, `writing()` for several steps under the same lock. Each
writer stages only its own paths.

A run can write its repository's `.git`, so these calls read no config and run no hook from it
(`git/ownview.py`, [sandboxing](sandboxing.md) § The run's own `.git`). After each commit git runs
`deploy/post-commit`, which pushes to the origin the engine was given; a push that fails never fails
the commit.

A git process that dies while holding `<gitdir>/index.lock` leaves the file behind. From then on
every write to that repo fails while every read works, so nobody notices. Three rules prevent it:

- **Git is terminated, never killed outright.** It removes its lock on SIGTERM and cannot on
  SIGKILL. A call past its timeout (30 s) goes through `procgroup.terminate`: SIGTERM to the whole
  process group, and SIGKILL only for what is left 30 s later. The jailed commands use the same
  helper, since git is often a grandchild there.
- **A read never takes the lock.** Every call sets `GIT_OPTIONAL_LOCKS=0`.
- **A commit that does not land says so.** `commit()` returns a `Commit` (`committed`, `clean`,
  `unversioned` or `failed`) and files `commit_failed`. Callers use it directly, so no wrapper can
  drop the result.

A lock that was left anyway is removed only when it is provably stale (`git/indexlock.py`). All of
this must hold while the repo's commit lock is held:

1. no visible git process works in the repo, and one that cannot be inspected counts as working;
2. the lock is empty, since an interactive `git commit -a` keeps content in it while its editor is
   open;
3. it is older than ten minutes, the margin for a git on another host or outside the container.

The file is checked again before it is deleted, and the removal is filed as `git_lock_cleared`. A
lock that fails any condition stays, and the commit that met it fails with the reason.

## Observing the daemon

The web process records its own slowness, because a stalled daemon cannot be asked about it later.

- **Slow requests.** A request over 2 s is logged and kept with where its time went: before the
  handler, in it, or in sending (`web/diagnostics/slow_requests.py`, `web/diagnostics/phases.py`).
  `GET /api/debug/slow` lists the recent ones.
- **Stall samples.** While such a request is still waiting, a separate thread writes every thread's
  stack to `.control/slow-samples/`, and again at 8 s and 32 s
  (`web/diagnostics/stall_watch.py`). It is a thread because a blocked event loop runs no
  callbacks.
- **Threads and pools.** `GET /api/debug/threads` shows every stack and both thread pools. Request
  handlers run on one pool, and disk, SSH and stream work on the other (`web/live/ioload.py`);
  jobs queued on the second mean waiting, not slowness.

Both routes need the operator's token. The container carries `SYS_PTRACE`, so `py-spy dump` works
inside it.
