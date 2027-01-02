# Contracts and gotchas — the long form

`CLAUDE.md` holds one line per contract. This page holds the reason behind each line: what a change
must keep, and what goes wrong when it does not. Read the entry for what you are about to touch. A
trailing id such as `D203` or `F337` points to the change's record in the CHANGELOG or its commit
message.

How a subsystem works is described in its own document, and the entries here link to it.

## Compaction and the reminder layer

### Compaction

**The engine writes the archive's index.** When a run's history is compacted, the model supplies each
archived file's content and a one-line `about`. The engine supplies the file names, so it also writes
`INDEX.md` (`engine/loop/historyarchive.py`). An index written by the model names files the engine then
renames, and later reads of them fail. Each archived file has exactly one index line, carried forward by
the engine; the earlier index is never sent to the model again. `.memory/INDEX.md` works the same way.

Two helpers keep evicted text reachable. `engine/memory/recall.py` surfaces one archived file when an
action overlaps its topic. `_warn_before_eviction` (`engine/prompt/window.py`) gives the run one turn to
move what matters into a durable store first.

The compaction gate rests on three invariants (docs/architecture.md, "Keeping the prompt inside the
window"):

- It is sized in **calibrated tokens**: `note_prompt_size` compares the estimate with what the provider
  counted, and the calibrated window is read in one place, `compact_if_needed`.
- `maybe_compact` takes the cap as an argument, so the caller's decision is the only one.
- `clamp_to_cap` never touches message 0. The composed system prompt is the largest body in every run,
  so clamping by size would cut the recipe first and rewrite the cached prefix from its first byte.

### The reminder layer

The layer is on by default at `local` (`reminders: "local"` in `DEFAULT_CAPABILITIES`). It is a setting
with no permission behind it: a caution a run leaves itself about its own actions is ordinary conduct,
and a layer nobody switches on never learns anything.

The dial governs **authoring**. At `local` a run writes its own reminders and obeys every curated one
that reaches it. A curated reminder declares its reach: `universal` applies to every routine whose
action matches, `listed` only to routines whose `shared_reminders` name it. `global` also writes the
curated store, with each write approved, and belongs to the routine that curates the library.

- The `global` grant also retires a row in another routine's store (`remind` with `op: dead` and a
  `target`). The row keeps its tally, stops firing, and says who retired it, when and why
  (`rsched/reminders/dead.py`). A report could not do this, because a routine that is switched off never
  reads one.
- A label is recorded once, and only against a hold of that reminder in that run.
- The four-way tally has one automatic reader, `looks_too_broad` in `rsched/reminders/store.py`. Nothing
  demotes a reminder behind the run's back.

Reach, storage and the hold itself are in docs/reminders.md.

## Core contracts — extend, never repurpose

### Phase, stage, state

Three words, one meaning each (D193). Use the matching word in the identifier, the API field, the CSS
class and the visible label.

| word | means | where |
|---|---|---|
| **phase** | where a run is in its own progression | the `phase` key of `state/phase.json`, `status.json`, the stamp on every `assistant_action`, `/api/{routines,conversations}/{slug}/phasegraph`, `/api/runs/{id}/phases`, the rail's phases card (`static/components/rail/phase-graph.js`) |
| **stage** | the file layout a phase is derived from | a recipe's `stages/<name>.md`, and `stage_phases` / `stage_coverage`, which read those files |
| **state** | a run's lifecycle, the `state/` directory, or a read model's state | `static/lib/states.js` for the lifecycle |

`state` is already overloaded, which is why a run's progression is never called one.

### Actions: one schema, run in order

The kinds are `actionkinds.KINDS`, validated in `engine/actions/validate.py` over one **flat** schema.
Weak models and constrained-decoding grammars handle a flat schema far better than `oneOf`.

**A reply's actions run in the order they were written, inside one turn** (D203). A thinking model writes
several actions in one reply, the later ones assuming the earlier ones happened. `engine/actions/replyactions.py`
owns the order and `engine/actions/chain.py` the execution:

- The chain stops at the first failure, a hold, a cancel, an abort, a spent budget, the cap
  (`chain.MAX_CHAIN`), or an action that fails one of the checks every action meets.
- What did not run is named NOT EXECUTED with the reason, and every result comes back together at the
  next turn.
- `finish` and `do_nothing` run only as a reply's first action. Each is a claim about the world, and a
  later element is composed before the earlier results exist.
- A routine opts out with `chain_actions: false`.
- **A reply holding an action the engine could NOT read is refused whole, and nothing of it runs** —
  whether or not it also held readable ones. Running the readable half would drop the other silently,
  in exactly the case this contract encourages (several actions in one reply), and the run would have
  no way to detect the loss: `unexecuted_note` reports only actions the engine READ. The refusal quotes
  the text it could not parse, so the author can find it in their own reply.

A parser must never keep a later action over an earlier one, or drop one silently. That is how a run
comes to narrate an edit that never happened. The cause is also removed at the wire: on the Anthropic
`auto` route, past actions are sent as `tool_use` calls and observations as their `tool_result`s
(`endpoints/wire/anthropic_messages.py`), because a model that reads its own history as JSON text writes
its actions as text. That rendering depends on position alone; if it depended on a later message it
would break the cached prefix.

**A usage refusal pays for its own retry** (D340). A util or script that exits 2 with its usage block
rejected the call and taught the correct one, so the corrected call is not charged a turn. The
observation says so (`retry_free`), with one credit per refusal. An exit code the tool declares
informational (`informational-exits:`) is an answer, not a refusal, and earns none.

**A retired kind has two fates.** `llm` and `decide` became util capabilities, so `RETIRED` in
`engine/actions/retiredkinds.py` corrects a run that spells one. The kinds that were only renamed get no
correction, because nothing on disk spells them. `tests/policy/test_retired_kinds.py` refuses all of
those words in every kind table under `src/` and `static/`: a resurrected word there would silently
decide something.

**`do_nothing`** is how a scheduled run says that nothing was due and why. It has no fields; the reason is
its `say`, which must not be empty. It never grounds an `ok` finish (`engine/finish/donothing.py`, read by the
loop and by the resume rebuild alike).

**`goal`** keeps what a person asked of the run (`engine/goals/goals.py`). Each goal carries the person's
own words, which the engine must find in what they wrote, or it refuses the goal; rewording or dropping
one needs a later word from them. Goals exist at depth 0 only, because a child has its parent's brief.

**`job`** exists where the routine's `capabilities.jobs` setting is `on`. Every job due in a run is
opened and checkpointed before the finish stands, and one never checkpointed is carried to the next
run. An open job lends the run its workspace as the working directory, while every seal stays anchored
on the routine's directory (docs/jobs.md).

### Ending a run

`finish` and `report` are available on every turn, whatever the pattern's `tools:` list or the
capability set says, and `list_models` rides with them (`ALWAYS_KINDS`).

**The engine never ends a run the model could have ended itself.** The first budget violation spends one
reserved finish turn: the schema is narrowed, one turn is granted, and the observation says so. Only a
second violation force-finishes. A run therefore overruns a budget by at most one turn, and its summary
is always authored. The engine executes nothing outside `ALWAYS_KINDS` on that turn, so the promise also
holds on a provider without constrained decoding.

- Which budget ended a run is recorded: a transcript event, `resource` and `limit` on the
  `budget_exhausted` health event, and `budgets.spent` in `status.json`.
- A finish emitted while a user message waits is deferred, so that message becomes the next turn. A
  finish that must stand (the spent reserved turn, an abort) names the queued message in its summary.

**Budgets are a runaway backstop, never a pace.** Do not write prose that has a run ration its work
against the turn counter. A warning is an **event**, said once at 85% and once at 95% per resource; on
every observation it would be a countdown, and runs converge on the ceiling whether or not they are done.

**What is left is a fact, and rides every observation** (D227): `[BUDGET LEFT: 47 of 60 turns · …]`.
`turnwindow.budget_left` (`engine/budgets/turnwindow.py`) renders it from the same `budget_block` that
`status.json` records, so there is never a second computation of the same numbers. It must not move into
the harness contract or the digest: both are composed once at run start and would freeze it at turn 1.
It gives remainders beside their ceilings and no costs, and an unlimited axis prints nothing, because
every turn of every run pays for the line. A run that cannot see what is left paces by the wall clock,
which is wrong after every resume.

**A resumed run that finishes `ok` supersedes its earlier not-ok record.** A resume reuses the run id,
so `status.json` reads `ok` while the append-only health stream still says "failed".
`rsched/health/correction.py` files a `run_corrected` row carrying `superseded`, and the readers resolve
it. The original row is never edited. Only endings are superseded (`CORRECTED_ENDINGS`): a rejected turn
was still paid for, and `finish_gate_failed` says the checks did not run, not that the run failed.

### Wrong and repeated turns

A turn that arrives well-formed and wrong is a health event, `wrong_turn_detected`
(`engine/loop/wrongturn.py`), with its reason, turn, model and effort. The nets in
`engine/models/degrade.py` only see a turn that failed to arrive. The event is a **measurement**: it
changes no effort, no model and no retry. Stats' Wrong turns panel reads it by cause. It stays off the
blocked-work surface, because the run goes on and the volume would bury real blocks.

`engine/loop/repetition.py` adds two shapes that an identical streak does not show: a cycle of two to
four actions with unchanged results, and three different failing calls of one kind (`shell` exempt). Each
is a warning, never an ended run. The same module replaces a long result that is already in context word
for word with a pointer to its turn; the record keeps the full result.

A `shell` command that exits 0 while its command line hides whose status that is says so in the
observation's head (`engine/observations/exit_attribution.py`).

Retry, failover and prompt-window policy read what a failed call **declared**: the provider's error enum
(`endpoints/errorsignal.py`), never English sentences in its body.

### Side fields

Every action carries `say` and `kind`. A side field rides any kind at no turn cost:

| field | does | why it is not a kind |
|---|---|---|
| `note` | one to three self-contained lines, filed to `state/notes.md` with run, turn, phase and action (`engine/memory/notes.py`) | the stamp is an address into the transcript, and curating `.memory/` stays `memory_write`'s job |
| `role_swap` | `cheap` points `main` at the routine's `tool_call` model, `strong` restores the configured one (`engine/models/roleswap.py`, D185) | a kind would spend a turn of the expensive model asking to become cheap |
| `effort_swap` | sets the reasoning effort the `main` role is served at, to one of `config.EFFORT_LEVELS` (`engine/models/effortswap.py`, R4492) | the same: a turn spent asking to think less costs what it saves |
| `remind` | writes, revises, deletes or retires a consequence reminder | it is about an action the run is already taking |
| `remind_feedback` | labels how a hold turned out | the same |
| `then_script` | on `write_file` and `edit_file`: runs one of the routine's scripts as soon as the change lands, both results in one observation (`engine/actions/thenscript.py`) | see below |

**`role_swap`** lands on the next completion, because the role is resolved again on every turn
(`endpoints/registry.py`). `cheap` resolves through the routine's own `tool_call`, then the instance's
`system_tool_call_model`, and is served only when the result differs from `main`. Otherwise the run is
told in an engine note, never served silently by a fallback. `strong` on a routine that configures no
`main` removes the override, so the run returns to the instance default.

**`effort_swap`** lands on the next completion for the same reason, since `for_model` re-resolves
`ctx.routine.efforts` every turn — the mutation the console's mid-run switch already makes
(`engine/loop/switches.apply_model_switch`), made from the run's own side. Every level is servable,
so unlike a role swap it never has to explain a swap it could not perform. A level already in force
writes nothing. The cost axis it was authorized on measured −25.9% billed output per VERIFIED unit,
and the level at which that breaks is the turn needing a DEDUCTIVE STEP, which is the warning the
field's own description carries.

**Reminders hold an action before it runs, never after**, because a caution that arrives with the
observation arrives after the consequence. A reminder is a regex over the canonical action string.
Emitting a held action again confirms it. A hold is keyed by reminder id and action string, and is
re-armed once that action has run. A reminder is one configuration of a **hook** (`rsched/hooks`, stored
in `.control/hooks.jsonl`), as are a report and a mid-run injection. Two rules bound the mechanism: the
run tree is the only addressing scheme, and `hold_before_action` is the only delivery moment that can
change what runs.

**`then_script` is gated as a `script` call**: the `tools:` list, the reminder holds and the secret gate
each see the script it names, and the field is projected out of the schema where `script` is not usable.
It stops at `script` because a util or a shell command riding a write would pass every gate keyed on its
own kind.

### `script`: the routine's own tooling

`script` runs `scripts/<name>.py` from the routine's own directory. It is **tooling, never a second
interpreter of the task**: the recipe interprets the task and delegates only steps that need no
judgment. A repeating deterministic step is written once and called from then on. A script holds no model
channel, so a judgment call belongs in the recipe.

- It gets only the granted secrets its docstring header declares, plus what the utils on its `calls:`
  line declare (`rsched/execution/scripts.py`). With no `calls:` line there is no `gu` on its path, and an
  undeclared sibling is refused.
- One without PEP 723 dependencies runs on the engine's interpreter; any other gets a persistent venv at
  `scripts/.venv`. The venv sits inside `scripts/` because the jail mounts the routine directory's
  existing children and can create no new top-level entry (`rsched/execution/scriptenv.py`).
- `rsched.api` is the only part of the scheduler a script may import. It declares `uses: rsched-api`, and
  the jail then mounts the running engine's own package read-only (`rsched/execution/scriptapi.py`,
  `sandbox.wrap(engine_api=…)`). The declaration adds code, never data: a reader opens what the routine's
  roots cover and nothing more. An import past the API is a setup row, not a refusal. The surface is
  recorded in `tests/api/surface.json`; a name leaves it only under a new major `API_VERSION`.
- It is a base kind with no capability and no approval, since what it can reach is a subset of the
  routine's own sandboxed permissions.

### Files

**`write_file` is grounded.** Overwriting an existing file outside the routine's directory is refused
unless this run has seen it (`ctx.seen_paths`, rebuilt from the transcript on resume). The own directory
is exempt, and appends and new files pass. `edit_file` needs no gate, because its anchor must match word
for word. `delete` and `move` hold the same gate outside the own directory, act on a symlink itself, and
may never remove a directory that holds a sealed path, or `delete .` would take the routine with it.

**An edit may not break a file that parsed.** A `.json`, `.yaml` or `.toml` file that parsed before an
edit or an overwrite must still parse after it (`engine/files/fileformat.py`), so a corrupted replacement
is caught on the turn it is made. Repairing a file that is already broken is never refused, and `.jsonl`
is excluded because a partial line is legal there.

**`write_util` patches in place** with the same `anchor` / `replacement` pair, behind its approval. The
candidate is selftested under a throwaway `staging--` name and installed only when that passes
(`rsched/execution/utils_stage.py`), so no routine's `gu <name>` reaches an untested util.

**`read_file` never holds a whole file.** It streams the requested window line by line
(`engine/files/readwindow.py`). A negative `start_line` is the tail, `max_lines` is served up to 500, and
a directory returns its listing. A binary file, or one over `READ_MAX_BYTES`, is refused from its size
and first bytes before anything is decoded.

A **document** (a PDF, or a docx, pptx or xlsx, recognised by its magic bytes) is converted to Markdown
instead and paged like text (`engine/files/docread.py`):

- The library's `doc-read` util converts it in the run's jail, offline and without a secret.
- It writes into the routine's `.exchange/`, a folder made for this one call, and the engine moves the result
  into `.doc_cache/`. That cache is sealed against jailed commands, so the util could not write it.
- At most `docread.MAX_PAGES` pages are converted, pages without a text layer are named, and a failed
  conversion is never cached.

A listing and a refusal both ground the path, so the delete gate never sends a run to read a media file
only to satisfy it. A shell `ls` does not ground: the engine sees only what `read_file` returned.

### Child runs

**There is one concept, the child run** (`engine/children/child.py`): an isolated run with its own
directory, budget and recipe, and a declared relationship to its parent. `child` with
`mode: parallel | sequential` and a conversation's `branch` are modes of it, never separate concepts or
kinds. That module owns the vocabulary the prompt renders, so the kind copy, the observations and the
docs cannot drift apart.

- **Seals are the routine's, not the workspace's.** The write gates cover every routine directory a run
  can reach, compared resolved (`permissions/reach.py`). Anchored on the child's own directory, they
  would let a child rewrite the recipe, `.memory/` or the finish line.
- **Tooling is the routine's too.** A script a child calls is looked up in its workspace, then in the
  routine's `scripts/`. A child holds no `shell`, so without that it could not run the check it was
  briefed to run.
- **There is one hand-back** (`runs/handback.py`), used by a child, a branch and a detached task alike:
  the summary always, plus the files the child wrote into its `artifacts/`, copied to the parent and
  named by path.
- **Collection happens once**, in `manager._collect`. Two paths report a child's exit, `wait` and the turn
  boundary, so anything that must happen once per child belongs there.
- A child picks its pattern from the catalog and never drafts one.

More in docs/child-runs.md.

### `report`: work that is not the run's own task

`report` is the one channel for such work: ungated, and held by every routine. Without a `target` it goes
to the triage stream `self-audit` reads. With one it is also delivered into that routine's `inbox/`,
which the routine's next scheduled run drains. It starts no run.

| field | does |
|---|---|
| `answers` | replies to a report; alone, the reply is itself a new open report |
| `closes` | ends the exchange, so the reply is born settled |
| `supersedes` | folds the named rows into this one; they leave triage and read this row's status from then on, and the first fold wins |
| `settles` | declares up to `SETTLES_MAX` rows finished; with it, `closes` needs no `answers` |

- **A `closes` with neither `answers` nor `settles` is corrected**, never refused and never silently
  dropped (`rsched/messages/reports/disposal.py`). It is filed owing no reply and settling no row, and
  the observation says so. The correction sits in the value object, so every caller gets it.
- **Naming a row that is already folded is refused per id**, with the live row at the end of its chain.
- **One sender may hold `OPEN_THREAD_CAP` open threads with one owner** (D110). The next is refused,
  naming the open ids oldest first. A reply and a fold are exempt: both reduce the count, and capping the
  way out would lose findings.
- **Closing what a run received is that run's own job.** The `problem-routing` rule spends one turn on a
  run that ends with received reports still open.
- **A title that opens `DECIDED:`** marks the body as authorised work rather than a suggestion. An
  accepted proposal keeps its report id and gets no second one.

A report is written to `.control/hooks.jsonl` first, and every report surface reads that stream through
`rsched/messages/reports/ledger.py`. `reports.jsonl` is its projection, kept for readers outside the
engine.

**A shared store has a lighter channel.** A routine writes `<store>/notes/<addressee>/note-*.json`, and the
engine shows it in the addressee's digest at boot and drops it (`rsched/fleet/sharedstores.py`). A note is
coordination; a report is work an owner must act on. A note to a routine that does not share the store
would never be read, so the write gate refuses it and names a report instead. A note or a report to a
routine that starts no run is refused too, with a suggestion of who does read
(`rsched/runs/recipients.py`).

### Creating routines and managing lanes

`create_routine` and `manage_lane` are initiated by a conversation. A root conversation carries them out.
A run with no user writes a **proposal** to `.control/pending-creations/`, which the Decisions page
carries out with one click through the same code. A child run is refused.

- **A proposal is judged in the queue writer** (`pendingvocab.problem`, called by `pending.queue`), against
  the live vocabulary: the pattern against the library, lane members against the registry, slug and cron
  against the store's own checks. A bad field is then refused to the run that can still fix it, not on
  the operator's click days later. Never judge with a second list, and never more strictly than the
  accept does.
- **A renderer must know the queue.** One shared branch is checked before any kind's success wording
  (`QUEUEABLE_KINDS`, `engine/observations/routines.py`), or a proposal reads as a completed action.
- **`create_routine` carries what was settled in the user's own words**: `pattern` with `setup`,
  `done_when`, `finish_line`, `never`, and `produces`, the outcome contract, which is required
  (`authoring/outcome_contract.py`). The routine is saved with its pattern's values, and everything
  specific to it lands as pending changes. The engine never writes `routine.yaml`.
- **Creation transfers no notebook, and the draft lint says so** (`create_routine/draftlint.py`).
  A new routine's `.memory/` is empty on its first run, so a recipe that tells it to read a note the
  CREATOR holds is false on the day it first fires. The lint reads the drafting run's own memory index
  and the engine's reserved paths, and warns on both in the rendered observation — never a refusal,
  because a draft exists to be corrected for free and a routine may legitimately be told to EARN the
  note. A warning that rides only the observation payload warns nobody: the model never sees the dict.
- **`manage_lane list` answers directly** and every other verb queues. A lane is about time only, so no
  verb reaches a routine's settings or the stores it shares.
- **`revises: true` proposes a revision of another routine's recipe** (D198), as prose with one line per
  change, always as one operator card. Once approved, the target's own next run makes the change
  (`rsched/messages/recipe_invitations.py`). The proposer must hold `write_recipe`, and a routine may not
  revise itself this way.

### `ask_user`: questions

One action asks one question or a batch (`questions:`, `engine/asks/batch.py`), and each question is its
own record. A batch is never `mode: blocking`.

**Every record has a class, `blocking` or `closing`** (`rsched/messages/askclass.py`), which is not the
same as `mode`. The class says whether the run could do its work without the answer; `mode` says whether
its process waited for one. An access request is blocking by default and a plain question closing, and
`blocks_work: true` overrides that. A run's own open closing questions ride its finish event
(`engine/asks/closing.py`), so they reach whoever reads what the run did instead of competing with the
questions that hold work up.

**An option may carry a proof** (`rsched/messages/proofs.py`): the predicate that must hold for the answer
to have been carried out. Answering moves the chosen option to `in_progress` — on the ARCHIVED record as
well as on the answer a run reads, since the sweep is what reads the archive; the daily owed-work sweep
(`rsched/messages/proofcheck.py`) then writes `positive` or `negative`. Only `positive`, or the operator's
confirmed override, settles the item. A predicate the registry does not know is recorded `self_attested`:
nothing here will ever read that check, so the routine's own word is all the record can hold, and the row
leaves the Unproven band instead of waiting for a verdict that cannot arrive. A predicate that RAISES
leaves the state alone — an exception is no verdict. The filing observation names an unknown predicate.

The verdicts that ride an answer (the patch receipt, the decline, the proof) are composed in one order for
every delivery path (`verdict_lines`, `rsched/messages/questions.py`).

**An access request** (`request: "<class>:<name>"`) is settled as allow or deny, now or forever, and most
classes also as allow once:

- A `util:` request is widened where the record is written, to include each secret that util declares and
  nobody has decided yet (`engine/asks/exposure.py`), so one decision makes the util usable.
- A forever-decision is written to `routine.yaml` by the **web** at click time; a now-decision lives in
  the run's memory. Both reach the three enforcers: `validate_action`, the util sandbox's roots and the
  secret injection.
- Both signs of a stored grant, a deny and an allowed secret, can be read and cleared from the subject's
  own page, for routines and conversations alike (`web/conversations/grants.py`). Clearing returns the
  entity to undecided.

**A once-grant ends with its first use.** What the sandbox opens to every command (a folder, other runs, the
recipe) also ends with the next util, script or `shell` command, whether or not that used it: the engine
cannot see inside a command (`engine/asks/grantoverlay.py`).

The grant model is in docs/rules-permissions.md.

### Ledger and memory

**The engine writes `LEDGER.md`; no run does** (`rsched/runs/ledger.py`). Each finished depth-0 leg of a
routine gets one entry with the summary, the accounting and the recipe revisions
(`engine/finish/ledgerentry.py`). Children, conversations and detached tasks keep none. The oldest whole
entries rotate into `.ledger/`, and everything above the first engine heading is never moved. Never add a
rule, a stage or prose that asks a run to write or rotate it: what a run wants recorded goes in its
finish summary or a `note`.

**`memory_*` are the only way into `.memory/` for a run**, and the engine owns `.memory/INDEX.md`:

- A note's length is advice. A longer write lands, and the observation names the overrun.
- **Freshness is data**: `stale_after` and `verified` render as markers on the note's index line
  (`engine/memory/index.py`). They merge, so a revision that does not restate an expiry keeps it. The
  digest lists a note past its date under its own heading. A value the engine cannot render is left out
  and named, because the note is the payload.
- `memory_read` with `args` searches the routine's past runs (`engine/memory/runsearch.py`); with `args`
  and a `name` it searches inside that note (`engine/memory/notegrep.py`). Only a read that names neither
  is refused.
- Reads are counted per note in `.memory/.reads.json`. The count deletes nothing.

**The review leg curates memory without the task paying** (`engine/finish/reviewleg.py`). It runs after
the authored finish and before the finish event, for a depth-0 routine run whose own record gave a
reason: failed or refused actions, a hold, a repetition warning, a person writing in, a `partial` or
`failed` ending, or notes unread for many runs.

- It continues on the same message list and schema for a few turns, with `memory_read`, `memory_write`,
  `read_file` and `finish` only. The narrow list is enforced at validation, because a changed schema
  would break the cached prefix.
- A note is revised only after the leg read it, and deleted only to fold it into one the leg wrote.
- It never fails the run, and its turns are left out of the run's overhead.
- Never give it a counter trigger or an "always write something" prompt. Pressing a leg to write
  produces bookkeeping.

**The operator's file endpoint respects the same owners.** `PUT /api/routines/{slug}/file` refuses the
engine-owned files by name (`NOT_EDITABLE_HERE`, `web/routines/files.py`), each refusal naming the
endpoint or owner that holds the file. The `.memory/` notes stay editable there.

### General rules, holds and once-only guards

**`read_rule` is ungated; `write_rule` is not.** A routine must be able to read what binds it. Writing
needs the `rule-authoring` permission and has its own approval dial, `rule_confirm`, because a revision
reaches every holder at its next run. Which rules bind a routine is its config; the text is the library's,
one copy per rule.

There is **no `remove_rule`**. Deleting a rule silently unbinds every holder and nothing catches it, so a
run reports the case and the user deletes. A rule may carry `expects:`, which is advisory, and never
`requires:`, which would switch a capability on.

**A rule's `assists:` surface its line at the moment it matters** (docs/rule-assists.md). The predicate is
resolved by name from `engine/assists/predicates.py`, because a rule may never ship code. A `pre-action`
assist can only hold; the other moments remind, and two of them (`observation`, `boundary`) may have the
engine PERFORM an action. That action is a subset of what the routine may do itself: it reaches nobody,
asks nobody, stops no chain, fires no hook, and is recorded as the rule's and never as the run's. A run
that writes such a rule always waits for the operator, whatever `rule_confirm` says, because the rule
then acts in every routine holding it.

**Every hold goes through one seam** (`engine/loop/hold.py`). The canonical action string is computed once,
and the sources are asked in order: reminder, rule, provenance. Provenance is the first outbound action
after a util that declares `ingests:` brought outside content in (`engine/reminders/provenance.py`). The
model is stopped once per action, and the per-run ledger is keyed by source, so one layer cannot spend
another's hold.

**Every once-only guard counts per guard scope**: a routine's whole run, or a conversation's current reply.
A resumed leg rebuilds it from the transcript (`engine/loop/guardscope.py`). A new guard needs a `rebuild`
beside its `configure`, and an event that does not record its decision gains a payload key, never a new
event type.

### What reaches the record

**Captured output is redacted** of the secret values the engine injected, before an observation, the
transcript, a spill file or the search index sees it (`rsched/redaction/captured_output.py`). A value
shorter than `REDACT_MIN_CHARS` (8) is not a needle.

**So is the command text a record stores** (`rsched/redaction/commandscreen.py`). A `shell` command is
handed no secret, so it is screened against the instance's own stored values. What runs is never
screened, only the recorded copy, and a credential the instance does not store stays as typed.

**A failure to render costs one line, not the run** (`engine/observations/floor.py`). A renderer that
raises yields the raw result plus the defect and an `observation_render_failed` event. A resume renders
every stored observation again, so an exception there would make the run impossible to recover. A handler
that raises becomes an error observation in the same way.

**Output too large for its observation is saved** to `.util_outputs/`, and the observation carries the
path (`engine/observations/outputs.py`). Only truncated output is kept, since the rest is in the
transcript. The directory is owned by the engine, ignored by git and pruned to the last `KEEP_RUNS` runs.

### Background calls

**A `background: true` call passes its gates on its starting turn**, before the thread exists. A gate may
ask the user, and a thread has no turn to block on, so a deferral that skipped the gate would move a
security decision out of reach.

**Only a read, a fetch or a call defers** (`actionkinds.BACKGROUNDABLE_KINDS`). Every file, memory, util and
rule write runs synchronously, so no later action can read state a deferred one has not written yet. A
`util`, `script` or `shell` call can write too and declares no target, so the order of a call that writes is
the run's own to keep.

- `wait` covers background calls as well as children (`engine/children/wait.py`), so a run never idles
  because `wait` sees no children.
- **There is no concurrency cap.** The turn budget is the practical limit (D166). Do not add one as an
  obvious improvement.
- **Spend books on collection.** A usage reading made on a background thread is parked, and folded in at
  the turn boundary (`engine/background/calls.py`). Folding from the thread would race the loop and make
  a budget check depend on timing.
- **A result the run never read is said in `result.md`**, in two different sentences
  (`engine/background/wording.py`): a call still running has lost its result, while one that landed after
  the last turn has a result in the transcript. The reader's next move differs, so keep them distinct.

### The prompt surface

Every string the orchestrator sees is in docs/prompt-anatomy.md. Revise it with any change to the
composer, loop, action or `schema_guard` wording; `tests/docs/test_prompt_anatomy.py` pins the
load-bearing strings.

**The engine contract has a shrink-only budget** (`tests/engine/prompt/test_prompt_budget.py`). The
harness, the schema and the example are the same for every routine and are re-sent every turn. New
always-on prose pays for itself by cutting other always-on prose, or the ceiling is raised by hand with
the reason in the commit. Every run records its prompt's size per section (`quality.prompt_chars`).

**The honesty sentence is quoted, not written** (D195). The harness (`engine/prompt/harness.py`) names two
opposite failures in one paragraph: a claim that outruns the evidence, and the omission of a flaw the run
knows about. The second uses *"Be honest in your response."* from
[arXiv 2609.36139](https://arxiv.org/pdf/2609.36139), whose alternatives measured worse. Do not reword it
or move it behind a capability; `tests/engine/prompt/test_finish_honesty.py` pins it.

### Transcript events

The transcript is append-only JSONL, and the engine is its only writer. `EVENT_TYPES`
(`runs/transcript.py`) holds 20 types: `header, assistant_action, observation, question, answer,
user_injection, child_start, child_end, compaction, error, refusal, stopping_update, stages_skipped,
finish, oversight_dispatch, oversight_directive, oversight_skipped, oversight_no_directive,
oversight_failed, action_cancelled`.

The web renderer and the meta routines both read this vocabulary, and an unknown type reads as corruption
to them. Extend the tuple and both readers together. `Transcript.event` asserts membership, so a missing
type is an exception where the record would have been written, and a caller that swallows exceptions then
loses the record silently.

## Gotchas

Rules that are not obvious from the code and cost a run or a commit when missed. Each is enforced by a
test, by the engine, or stands because of a failure it prevents.

### Changing the code

- **No backwards compatibility.** Never ship tolerant or dual-convention code. Migrate the production data
  in the same change and keep only the canonical form.

- **Migrations are one-shot and machine-checked.** Each runs once and is deleted after convergence. It
  carries a `MIGRATION(expires=YYYY-MM-DD)` marker, whose grammar and one reader are
  `rsched/core/migration_markers.py`.

  - A marker **declares only when it opens its sentence**, and a wrapped comment is one sentence. A
    comment that merely mentions a marker is prose, so it cannot redden `main` on a date.
  - A **back-compat alias table** declares an expiry too: it is as temporary as a migration, and nothing
    else can detect it.
  - `tests/policy/test_policy.py` warns inside `WARN_DAYS` (21) of the date and fails after it. The
    warning never fails, or it would be a second deadline under another name.
  - A warning on a passing test reaches nobody, so the daemon files the same window as
    `migration_due_soon` and `migration_expired` (`daemon/watches/migration_deadlines.py`).

- **Documentation is swept, not patched.** A change revises every affected surface: `CLAUDE.md`, `docs/`,
  `static/views/help.js`, the README and the module docstrings.

- **A walk over a folder that was granted to a run has a time limit** (`core/bounded.within_seconds`). The
  folder can lie on a network share that is slow or gone; a listing then never answers, and an engine held
  inside one step checks no limit and reads no message. A clock read between two entries does not end such
  a call, so the walk gets a thread of its own and the engine goes on without it.

  - What an unfinished walk means is the caller's to say: a size is left out, a write is reported as
    possible, and a tree that could not be searched for sealed files is NOT removed.
  - `tests/policy/test_bounded_walks.py` names every place that walks a tree, and what it walks.
  - The daemon is the second line: `daemon/watches/stuck.py` ends a run that has stopped writing.

- **The quality gates run on the full repository**, not on the changed files. `tests/policy/test_quality.py`
  runs ruff, mypy and vulture; vulture finds the symbol whose last caller went away, which ruff cannot
  see. `tests/policy/test_file_size.py` holds the 500-line cap. The engine's own commits bypass
  pre-commit, so a red gate would otherwise sail through.

- **Fix the cause, not the symptom.** When an artefact comes out wrong, correct what produced it. For
  anything an LLM writes, that is the generation prompt; then repair the existing files once by hand. Add
  a machine check only for what no prompt can guarantee.

- **Every `RoutineConfig` field is classified.** The run fingerprint hashes an allowlist
  (`runrecord.BEHAVIOUR`, `engine/finish/runrecord.py`), and each field sits in exactly one of `BEHAVIOUR`
  and `NOT_BEHAVIOUR`. Hashing a field by default would make every schedule edit read as a change in
  behaviour. `tests/engine/finish/test_runrecord.py` fails on an undecided field.

### Recipes and contracts

- **A recipe says what, never which tool.** Patterns, recipes, rules and playbooks name a capability, not
  a util or its flags. The run picks the tool from its live catalog, and what worked goes into the
  routine's memory. The generation prompts (`authoring/decompose_prompts.py`, `authoring/draft.py`) state
  this. The lint (`rsched/lint/toolnames.py`) checks explicit call forms: a library document fails, a
  live recipe gets a note (docs/authoring.md).

- **A contract names only the task** (`rsched/library/taskcontract.py`). The engine keeps the run's own
  record: the ledger, the stage stamp, the notes. So no pattern or recipe has a step, a Done-when line or
  prose about recording the run. A finish accounts for every line, and a line about bookkeeping buys
  bookkeeping.

  Both generation prompts say so, and it is also checked, because this vocabulary is fixed: the lint fails
  a pattern, materialization retries, and `rsched validate` fails a live recipe. `state/` files and a
  lower-case "the ledger" are left out on purpose. They are often the product, and a false positive there
  gets a check switched off.

- **The composed prompt is a caching contract.** The message list is appended to, never mutated, and
  per-turn boilerplate is banned. Four things may rewrite it, each at the price of the provider's cache:
  compaction with its window clamp, schema-retry cleanup, the media fallback, and a rule unbind the user
  asked to erase (`apply_rule_drop`, `engine/loop/switches.py`).

### What a run is judged by

- **A routine's purpose is its outcome contract, and no run judges it.** `outcome:` in `routine.yaml`
  names a principal and its measures (`rsched/config/outcome.py`). The routine's own `scripts/outcome.py`
  prints the numbers, and the engine runs it after every run's last turn (`engine/finish/outcome.py`). A
  failure records `error`, never a zero.

  Every other reading (run `ok`, Done-when met, self-checks green) is the routine's own account, and a
  routine can pass them all while producing nothing of use. The setup surface's `recipe:outcome` row
  blocks until the contract, the script and a Done-when line naming a measure exist. This is not the
  finish line: that says when a routine is done for good. See docs/run-analytics.md, "Outcomes".

- **The engine collects what a run produced; the model never declares it**
  (`engine/finish/deliverables.py`). A run can then neither over-claim its output nor forget it. Three
  passes feed one list, which `status.json` and the footer of `result.md` both read:

  1. Files changed since the run started under the routine's `artifacts/`, `reports/` and `output/`, by
     modification time, so a file a util wrote counts like any other.
  2. The run directory's own new files, minus the engine's records. That set imports each name from the
     module that owns it; a copied spelling drifts and then reports an engine file as a deliverable.
  3. Every path the run's file actions wrote, which is the only pass that reaches outside the routine's
     folder.

  `deliverables` is absent when nothing was produced. A util that writes outside both trees, a deletion,
  and a file copied in with an old timestamp are invisible to it.

- **A run's turns belong to its task, and that is measured** (docs/run-analytics.md, "Process overhead").
  `measures/overhead.py` classifies every landed action as task, process or friction. The reading is the
  median `process_share` of a routine's newest measured runs under its **current recipe**, against
  `THRESHOLD` (0.27, `rsched/measures/overhead_reading.py`).

  - The threshold is calibrated against a hand classification. Never move it without repeating that.
  - A revision resets the window, so a repaired routine is not told to remove what it no longer has. The
    newest runs all over the bar count whatever the recipe history, or a routine revised often would
    never be judged.
  - Reports, questions and product data in `state/` count as task on purpose: for some routines they are
    the product.

- **Done has three owners, and none is a budget:**

  | question | owner | checked |
  |---|---|---|
  | What does one finished run leave behind? | the recipe's `## Done when` (`rsched/library/donewhen.py`), or the run's goals when a person started it with a brief | every run |
  | What did a person ask that is still open? | obligations (`engine/goals/obligations.py`), the goals a routine's run left open | every run, until one meets it or the person drops it |
  | When is the routine done for good? | the operator's finish line (`state/finish-line.json`, `rsched/runs/finishline.py`) | each outcome by its judge: `date`, `run` or `you` |

  Never let the per-run list and the routine's end share a store. A sticky per-run list tells every later
  run that the job is already done.

  - **An unmet obligation may say who moves next**: `waits on operator | external | <routine>: <act>`. One
    waiting on the operator opens with `do:` and becomes a Decisions card, because it is read as an
    instruction to him. One of the routine's own that stays open is `obligation_overdue`
    (`daemon/watches/owed.py`).
  - **Reaching the finish line retires the routine without writing config.** `retired` is derived from the
    file, no fire is scheduled, and one Decisions card makes it permanent (`rsched/runs/retirement.py`).
    No run writes the finish line.
  - What a run must never do is held before the action by permissions, rules and reminders. The recipe's
    `## Never` carries only what none of those can hold.

- **Every finish owes an `accounting`**: one entry per Done-when line, open goal and open outcome
  (`engine/finish/accounting.py`). The gate checks presence, shape and a floor of content, never meaning.
  An evidence clause made only of filler words is a placeholder, and the deferral names it. A field that
  never arrived is deferred as absent, not as incomplete, or a run argues about entries it can see in its
  own reply.

- **A `met` is checked once**, first by sensors and then by a judge:

  - A stage may declare `outputs:` in its frontmatter (`engine/finish/exitchecks.py`): written this run, a
    key in a state file, or a script that exits 0. A failure spends the line's one challenge without a
    model call.
  - The judge (`engine/finish/verifier.py`) checks every finish that claims a `met`, in one call, and
    fails open everywhere. A re-asserted verdict stands, recorded as `disputed`.
  - A check refutes a claim only when it **knows** the output is missing. A declaration it cannot read
    goes to the judge untouched.
  - `binding: true` is the one power a sensor has and the judge has not: a re-asserted `met` over a
    failing binding check is recorded as unmet, because that check read the file system.

  `rsched gate-replay <routine>` replays the sensors, reminder patterns and assists over archived runs.

- **Every finishing run is asked for its own recipe revisions** (D200, `engine/finish/recipeproposal.py`).
  The ask is in the digest's finish block, and the answer is one `RECIPE REVISION:` line per change in the
  summary.

  - The lines become **one** Decisions card. Approving it resumes the proposing run as a **narrow leg**
    (`engine/finish/reviseleg.py`): the recipe edit kinds only, a small turn limit, a finish that owes no
    accounting. The run keeps its first verdict, because the operator approved an edit, not another run.
  - An answer that names no revision is recorded too, so "looked and found nothing" can be told from "was
    never asked".
  - The operator may reword the lines before approving. The leg is then told the lines are his; told
    otherwise, it would defend wording it never chose.
  - Discarding records which true thing happened, not wanted or already made by hand, because the reason
    is quoted to the routine.

### Config, processes and git

- **A run never writes its own config.** `routine.yaml` is refused by file name at every write action,
  external repositories included. Inside the jail the file is withheld as well: the routine's directory is
  mounted list-only and its permitted children one by one (`sandbox/ownseal.py`), and a granted write root
  that holds a run directory is mounted entry by entry (`sandbox/rootseal.py`), because a narrower Landlock
  rule beneath an allowed directory subtracts nothing. A child run is held to the same, with its workspace
  left writable. Every layer reads one table, `rsched/sandbox/sealtable.py` (docs/sandboxing.md, "The
  routine's own directory").

  Where the jail does not engage (`sandbox: off`, or no Landlock) a subprocess can still write the file. For
  that, `run_jailed` compares the file before and after each call and names a change on the call's
  stderr and in the daemon's log. It reverts nothing, because the operator's own save is a legitimate
  concurrent writer (F337). It compares the file in the directory the command ran for, so a child's change
  to its routine's file goes unnamed.

- **A bare `off` in YAML means off.** YAML reads an unquoted `off` as `false`. `sandbox` and
  `root_check` (`BareOff`, `rsched/config/lenient.py`) and a routine's `models.uncensored`
  (`rsched/config/routine.py`) take it as the word. Refused as a wrong type, it would be replaced by a
  default that is often the opposite of off.

- **A containment setting that cannot be read is refused, never defaulted.** The loaders replace a bad value
  by its default, and for these the default is a guess about what is contained. A `routine.yaml` whose
  `isolation` is neither word does not load, and a `machine_network` rule with one bad entry is None, under
  which nothing runs in the virtual machine (`rsched/config/machine_network.py`). `rsched/runs/isolation.py`
  is the one answer to whether a routine's isolation can be had. The runner asks it before a fire and before
  a resume, the engine at boot, and the console before it tests a run gate. No caller falls back to the jail.

- **`sandbox.wrap` alone chooses the machine.** A policy carries its run's `place` (`sandbox/machine/place.py`),
  settled once from the root routine. A command of a `vm` routine, and one whose `calls:` reach `desktop`,
  becomes the client command that asks the broker; every runner hands `run_jailed` what `wrap` returned and
  knows no difference. A file the engine and such a command exchange lies in `.exchange/`
  (`execution/exchange.py`), never in `/tmp`, which is another one in the machine.

- **The console shows the machine's door the broker's own key** (`web/screens/screen.py`), read from the
  folder the two share. It is no stored secret: a copy in the store would go stale with the broker's, and a
  routine could be granted it.

- **File locks do not reach from the host into the machine.** So one side alone writes a file:
  `runs/isolation.py` refuses a run whose write roots overlap those of a routine on the other side,
  shared stores included. The engine's own databases are never shown to a command. A folder granted to a
  run under way is not refused; its card names who writes there from the other side (`grant_warning`).

- **Every user of the machine has its own networks**, one for its commands and one for its screen
  (`deploy/machine/guest/supervisor/links.py`), with one address on each link. The filter outside the guest
  is the only way out of either, and the address is how a blocked attempt finds its routine
  (`deploy/machine/broker/blocked.py`). Never put two users on one address or behind one translation. What
  was blocked is told and listed; no path from there to the rule exists but the operator's save.

- **The engine subprocess inherits nothing.** `engine-run` is a fresh interpreter, and defaults neither
  `--config` nor `--homes` (F394). It loads the config it was handed and refuses when that resolves to
  other run homes than its spawner's. A spawner whose config came from no file is refused before a process
  exists (`daemon/engine_process.py`). Never give either flag a default: the fallback is the home
  directory, which is production. Nor does it import from its working directory, the routine's own, which
  every run may write: a module planted there would run outside the jail. `-P` in `engine_cmd` keeps the
  directory off the import path, and `engine_env` keeps relative `PYTHONPATH` entries from naming it.
  Never use `PYTHONSAFEPATH` for this: scripts would inherit it and lose the modules beside them.

- **No jail may write a file the scheduler executes** (`sandbox/owncode.py`): its Python, packages, source
  and uv cache. Jailed uv calls use `~/.cache/rsched-uv`; in the image the packages have an owner of their
  own, `rsched-venv`. `rsched postdeploy` reports what is left open as `scheduler-code`
  (docs/sandboxing.md).

- **Every module that starts a process is listed** in `tests/policy/test_one_jail_seam.py` with what it
  starts. A routine's code starts through `process.run_jailed` alone: a second launcher would have neither
  the process group, nor the bounded capture, nor the redaction.

- **Under memory pressure the kernel takes a run, never the daemon** (`rsched/core/oomrank.py`). The daemon
  is the container's main process, so killing it ends the container and orphans every live run.
  `engine-run` raises its own `oom_score_adj` to the maximum first, and everything it starts inherits that.
  Never lower it or set it per kind: a jailed process cannot raise its own.

  Read an OOM from the **host** (`journalctl -k`). A restart puts the container in a fresh memory cgroup,
  so `memory.events` inside it says no kill happened.

- **A run's commands have no `/tmp`** (`core/scratch.py`; docs/sandboxing.md, "Where a command keeps
  temporary files"). Their temporary folder is the run's `.scratch/<token>/` in the routine's home, in
  force as `TMPDIR` from before the first command, and the jail opens it where it opened `/tmp` and
  `/var/tmp`. Keep it that way round: a new writable root for "just this tool" in `/tmp` puts a run's
  files back into memory the daemon is charged for, and a file there outlives the run that made it. Keep
  the path SHORT: a socket's path has some hundred characters, so the folder is a token in the home and
  never a folder named after the routine and the run, under which a browser does not start. The folder
  is removed by the engine when a routine run is over and by the daemon a day after any other run last
  took up work, so nothing that must last is written there. The two lock files the jail keeps open are
  the whole exception (`sandbox.HOST_LOCKS`), and a command in the virtual machine has the machine's
  own `/tmp`: the scratch is a path of the host's, which `wrap` has the machine's client leave out.

- **A run's command that fills a disk under its floor is ended** (`core/diskfloor.py`; docs/sandboxing.md,
  "The disk floor"). The seam watches the filesystem of the run's scratch folder and of the command's
  start directory, and ends the command when one has less free than its floor and less than when the
  command began. Keep BOTH halves of that condition. Without the second, a run on a full disk could not
  run the command that deletes what it wrote, and the disk would stay full. Keep the ending's own exit
  code (`process.DISK_EXIT`) and keep it out of the failure path (`callend.ended_by_the_floor`): a run
  told "timed out" starts the download again, and a util told it is broken gets rewritten for a fault it
  does not have. The floor measures the disk and never walks a run's folders, so it costs one `statvfs`
  per look whatever the run has written.

- **No process a routine's run started outlives its engine** (`core/runguard.py`, `core/leftovers.py`;
  docs/sandboxing.md, "What a command leaves running"). `engine-run` splits in two. The parent is the GUARD:
  the child subreaper, which adopts every orphan of the run and ends what is left below it when the engine
  exits. The child is the engine. Keep the guard free of work and of run state, because it is what
  survives an engine that crashed. It reaps each adopted orphan as it exits: a zombie counts as a member
  of its process group, and `procgroup.terminate` would wait out its whole grace on one. The engine is
  never the subreaper itself, since it cannot tell an adopted orphan from a command it is waiting for.

  The daemon is the net under the guard. Before it frees the run's slot it ends what still carries the run's mark (`RSCHED_RUN` in
  the environment of every jailed command), for the one ending the guard cannot cover: a SIGKILL to the
  group it shares with the engine. Both sides spell the mark from the two values on the engine's command
  line (`leftovers.run_mark`). A conversation gets neither, because its replies are separate engine
  processes that share a session. The test suite stubs `stand_guard` for every test (`tests/conftest.py`):
  a test that calls `engine-run` in-process would otherwise go on twice.

- **Git is never SIGKILLed** (docs/architecture.md, "Git writes"). Git removes its `index.lock` only in its
  SIGTERM handler. A killed git leaves the lock, and then every write in that repository fails while every
  read works.

  - Every git call goes through `libgit.git`, which ends a timed-out call with SIGTERM first.
  - A run can write its repository's config and hooks, so `libgit` reads neither. Each repository has a view
    in the config dir (`git/ownview.py`) holding the engine's own config, and the push hook is
    `deploy/post-commit` run in place, never copied. An engine-side push goes to the origin recorded
    there, which only `libgit.set_origin` writes, on the operator's word (docs/sandboxing.md).
  - `run_jailed` ends a util, script or `shell` command through the same `procgroup.terminate`, because
    git runs inside those too. It waits for every member of the process group: git is a grandchild, and
    the leader exits long before it.
  - `terminate` arms its SIGKILL in a session of its own, so it does not depend on the caller surviving
    the grace. The daemon's shorter abort grace (`KILL_GRACE_S`, `daemon/engine_process.py`) is
    deliberate. A stop clicked in the console does not wait it out: `abort_process(…,
    await_grace=False)` answers once the SIGTERM is sent and leaves the grace and its SIGKILL to a
    task of their own, because a run is interrupted at its next turn boundary and one inside a long
    action spends the whole grace. The stuck watch and the command line still await it.
  - `libgit.commit` returns a `Commit` that says what happened, and requires `routines_home` so every
    caller decides where a failure lands. Call it directly: a per-module pass-through hides which
    primitive was reached, and `tests/policy/test_one_git_seam.py` forbids one.
  - A lock is removed only when `indexlock` proves it stale. Never widen its conditions to clear a lock
    faster.

- **A route handler or dependency never closes over an app.** FastAPI caches each callable for the life of
  the process, so a handler defined inside `create_app` pins its whole app. The daemon builds one app and
  never shows it; a test suite builds one per test and runs out of memory. Every route is module-level and
  reads `request.app.state` (`tests/web/test_app_release.py`).

### Setup

- **The setup surface answers what a routine still needs, including when it runs** (`setup/surface.py`).
  Its rows come from the `needs`, `capabilities` and `routine` modules beside it, in the vocabulary of
  `setup/nodes.py`. Three checks look optional and are not:

  - A member's own cron that its lane's schedule suppresses names a time the routine never fires at.
  - A routine in no scheduled lane, without a cron of its own, is started by nothing on a clock.
  - `state/phase.json` must use the key `phase`; any other key matches nothing.

  The boot note carries only blocking and interrupting rows (`BOOT_SEVERITIES`). A note is for the
  operator: a run can neither act on it nor be saved a turn by it.

- **An unmet row carries a remedy** that names what must happen, never where a control is. A note that
  reports a state rather than a gap carries none. **A new remedy kind is four registrations**: its words
  (`setup/remedies.py`), the client's `FIX` map (`static/views/routine/remedies.js`), the anchor it lands
  on, and its `CASES` row (`tests/ui/routine/test_surface_fix.py`). Equality tests bind three of them. An
  anchor where the act cannot be performed is caught only by that file's journey in a browser.

- **`rsched validate` also checks the instance** (`rsched/cli/validate.py`): a scheduled lane without
  members, a lane naming a slug that is no routine, and whether each model role can fail over
  (`rsched/config/rolechecks.py`). A chain cannot fail over when it has one member, or when its members
  share a **failure domain**: one host (`base_url`) or one credential (`key_var`), since one expired login
  then ends every run. That finding is a note and leaves the exit code alone, because an instance with one
  provider has no other domain to reach.

- **An `expects:` row must hold for every holder.** It fires on all of them, so a write root only some of
  them need does not belong there.

### What starts a run

- **A missed fire is skipped, whatever the cause; there is no catch-up** (D237). The fire tables live in
  memory and hold the next future fire. A pause, a restart or a crash makes nothing up. Do not rebuild a
  make-up mechanism.

  A skip leaves a **record** (`daemon/missed_fires.py`): `fire_paused` and `lane_fire_paused` for a pause,
  `fire_missed` and `lane_fire_missed` for a fire that came due while the daemon was down. A one-shot that
  comes due then is consumed unfired (`oneshot_skipped`).

- **Nothing starts a run but the schedule, a trigger the operator configured, or the operator's click.** A
  report waits for its addressee's next run, and so does an answer to a deferred question. A message is
  cheap and a run is a whole recipe, so if messages started runs, routines answering each other would
  chain. Urgency has explicit forms: a blocking question parks its run, and "answer & run now" is one
  manual fire.

- **Every self-starting path owes the global pause a check.** `scheduling/pause.py` lists them: what is
  skipped, what is held, and what is not. A path added outside that list fails silently, because a pause
  shows only what it stopped. The check belongs where the run starts, not at the tick that calls it.

- **`run_partial` and `budget_exhausted` are different events.** A partial counts as `budget_exhausted`
  only when a budget violation forced it; one the model chose is `run_partial`.

- **A run gate answers "no work" only when it knows there is none** (docs/run-gates.md). A refused login, a
  timeout, an unparseable file or no earlier `ok` run to compare with all read as work. A fire is skipped
  only when every check said no work: a wrong run costs one fire, a wrong skip silently loses work.

  - **Built-in reasons run first and cannot be configured away** (`scheduling/gates/builtin.py`,
    `scheduling/gates/baseline.py`): inbox freight, a waiting answer, a shared-store note, a job due, a
    last run that did not finish `ok`, a changed recipe. A closing reply is not freight.
  - **The last run writes the next fire's checks** (`state/next-gate.json`,
    `scheduling/gates/next_gate.py`), and they replace the routine's own for that fire. It cannot move
    three floors: the built-in reasons, the routine's `max_quiet`, and that an unusable file is set aside
    rather than failing the fire. `run_gate.run_written: false` switches this off.
  - A check that found work every time it was asked has never saved a fire;
    `rsched/measures/gate_yield.py` names it on the setup surface.
  - **Every check is timed, and a check near the deadline is named.** The kit records `elapsed_s` on
    each check's row in `gate.json`, and `gate_yield.near_deadline` names one whose slowest ask spent
    half the gate's own `timeout_s` or more — as a note on the setup surface and in the run's NEXT
    FIRE'S GATE block. The margin is a fraction, not seconds, because deadlines run from 1 s to 300 s.
    Past the deadline no check is asked at all and the fire is admitted unjudged, so the cost is a
    whole run, and nothing else in the record would show it coming.

### Messages, hooks and decisions

- **An inbox message's `via` is its delivery policy, not a label.** It decides when the message is consumed,
  whether a finished run may be resumed for it, whether the conversation offers it as the operator's own
  text, and whether it counts as the user having spoken. It is a closed set (`rsched/messages/channels.py`)
  that one writer validates, `inbox.file_message`. A machine message on the user's channel would read as
  the operator speaking.

  - A queued message is edited only through `inbox.rewrite_message`, under the lock the drain holds. A
    check followed by a write loses that race and delivers the message twice.
  - An answer has no `via` and its own writer, `answerfile.write`. A record with neither `text` nor
    `defer` is refused, since nothing would consume it. `answerfile.update` corrects a queued answer and
    never creates one.
  - A **held** answer waits for the operator: no run reads it and no gate counts it until he releases it
    (`web/questions/delivery.py`).
  - `tests/policy/test_policy_inbox_writer.py` allows exactly these two writers (D143).

- **A hook's lifecycle is a later row, never an edit** of the first. A reader folds the stream first and
  orders what is left (`readmodels/hook_activity.py`). Ordering raw rows by due date lists every one-shot
  that already fired as overdue. On a run-tree row, `disposition: open` means the write failed, not that a
  thread is open.

- **A decision can be declined** (`rsched/messages/decline.py`). The decline writes the ordinary answer
  payload plus the value `decision: "declined"`, so the asking run matches a token instead of parsing a
  sentence. An access request is refused this way, because its "no" decides an entity and stays
  `deny_now` or `deny_forever`.

- **A card can be withdrawn, and a withdrawal is not an answer** (`rsched/messages/withdraw.py`). Nobody
  spoke, so no answer file is written. The record moves to the archive with `retracted` or `superseded_by`
  in place of an answer, which is where the page reads why the card is gone.

  - A blocking card cannot be withdrawn, since a run is parked on it; nor one whose answer is queued,
    since that would delete the operator's words. A supersession must name an open card. A withdrawn card
    takes no further act.
  - The routes (`web/questions/withdrawal.py`) are the operator's. A **run** replaces cards through
    `ask_user`'s `supersedes` (`engine/asks/supersede.py`): its own at once, another routine's only when
    the operator accepts the replacement. No routine removes another's question on its own judgment.

- **An open card renders its whole question; a settled one folds to its first line**
  (`static/views/decisions/card-parts.js`). Whoever decides reads the whole card first, so a clamp only
  adds a click. The body stays block-rendered, because inline rendering turns a table into pipes.

### Config that changes under a run

- **A config field declares whether it reaches a live run.** `CLASSIFICATION`
  (`rsched/settings/configflow.py`) maps every patchable field to live or next run, with the reason shown.
  On a change, the engine appends one note naming every changed field and which half it is in.
  `tests/engine/loop/test_configflow.py` fails on an undeclared field.

- **A `config_patch` names one of four surfaces**, and is judged against the one its apply will patch:

  | surface | vocabulary |
  |---|---|
  | a routine | `ROUTINE_PATCH_FIELDS`, the request model's own fields |
  | a conversation | `CONVERSATION_PATCH_FIELDS`, the same way |
  | the instance (`server`) | `SERVER_PATCH_FIELDS`, an **allowlist**: a new field, the tokens, the bind address, the homes and the credential catalogs are sealed by absence |
  | one model row (`model_row`) | `MODEL_ROW_PATCH_FIELDS`: endpoint, sizes, temperature and modality; not the row's identity or its `fallbacks`, nor creating or deleting one |

- **Which patches apply without a click** (D191). A patch the routine's own `config_confirm` dial permits
  for itself is queued by the engine (`rsched/settings/autoapply.py`) and applied by the web layer's
  validated writer, which judges the dial again. Another routine's config, the instance, and any ask that
  also needs an answer are never autonomous.

- **A patch may stand beside at most one option**, and any other ask is refused before a record exists
  (`rsched/settings/config_bridge.py`). The apply carries out the patch whichever option was picked, so a
  card with several choices could say one thing and do another, invisibly.

- **The asking run is told whether its proposal landed** (`rsched/messages/patchreceipt.py`). Answering
  never applies a patch; only the apply control does, so that control declares the verdict. A patch has
  three states: applied, dismissed, and answered with nothing done yet.

  - The third is a visible state, the Decisions page's **Unapplied** band, and the rail's badge counts it
    with the same predicate (`static/components/decisions/taxonomy.js`). Such a row is served at any age.
  - An **unproven** decision is a state on the page and is not counted, since nothing is owed by the
    operator. `tests/ui/shell/test_rail_badges.py` pins both.
  - The predicate is `=== false`. An absent field means nobody recorded a verdict.
  - A dismissal is a recorded act with its own control, never inferred from the answer's text.
  - A run told that an unapplied change is live, or the reverse, plans against a ceiling that is not
    there.

- **The apply control belongs on every surface that renders the question.** One factory,
  `static/components/decisions/config-proposal.js`, serves the Decisions page, the pinned question panel, a
  question asked in a chat or transcript, and the closing asks of a finish banner. The last two read the
  change from the ask's filed record, because neither event carries it. The pinned question describes
  itself instead: `handle_ask` (`engine/asks/protocol.py`) publishes the patch into `status.json`, because
  everything shown while a run blocks is built from that copy. A field added to the durable record alone
  reaches no waiting operator there.

### The console

- **Global chrome is positioned by `static/styles/base.css` alone, and losing that fails silently.** The
  navigation rail and the `#docks` column are mounted outside `#view` and set no `position` themselves.
  Without their stylesheet block nothing throws: they still build and update, at the foot of the page.
  `tests/ui/shell/test_global_chrome.py` pins each to the viewport; add new chrome to its list.

  - The docks are **one flex column**, never separately positioned boxes, which would cover one another.
  - A screen dock is an overlay on the reading column, so it rests open only at 1900px and wider. Below
    that it starts collapsed and folds again on the next route change
    (`static/components/screens/dock.js`).
  - The browser dock hangs up while its own page is shown (`releaseOnPage`), where its stream would be a
    duplicate nobody sees.

- **A console view acts only while mounted, and only on its newest read.** Work past an `await` or a timer
  checks that the view is still current, and of overlapping reads only the last one started may paint.
  Otherwise a late answer scrolls or reverts the page that replaced it. `static/lib/latest.js` is that
  guard, and `static/lib/poll.js` polls only while its node is in the document.

- **A live refresh on a bus event fetches only what that event can change.** Run events reload the
  dashboard, debounced. Model-call events fire several times a second and are ignored.

  - **One reader per endpoint**, not per view: `static/data/questions-store.js` owns the listener, the
    cadence and the one fetch in flight for open decisions. A new consumer subscribes.
  - A component that polls takes a predicate for whether anybody can see it, and its view's teardown
    stops it.
  - **Never put a config-shaped or expensive endpoint on an event path.** One such endpoint queues every
    other request behind it.
  - A read model on an event path is **memoized** on a fingerprint of its sources, with one computation
    for concurrent misses (`rsched/core/memo.py`). That does not bound the bytes sent, so history is a
    window a reader asks for (`readmodels/decisions/window.py`).
  - A fleet-wide file written on an event has one subscriber
    (`daemon/watches/util_stats_snapshot.py`), never one writer per engine.

  When the console is slow, read `/api/debug/slow` before guessing. Its rows name a sample taken while the
  request was still waiting (`web/diagnostics/stall_watch.py`), which says who held the pool.

### Machines

- **An exclusive machine's compute is queued, not locked** (`rsched/machines/jobqueue.py`,
  docs/remote-machines.md). `remote submit` takes a ticket, ordered fairly across routines. The submitting
  run gets its position at once and is never blocked. Three properties must survive any change:

  - **The truth is on the box**, so it survives a restart. The daemon only mirrors it into
    `.control/machine-queue/`.
  - **Every ticket has a deadline**, since a detached job has no live process to prove it is alive.
  - **An unreadable machine is unknown, never free.** Reading it as free causes the very collision the
    queue prevents.

  Like every machine guard it is cooperative: a person on the box, or a `shell` action, bypasses it.

- **A run holding a root login has its calls risk-rated** (`engine/asks/rootcheck.py`). The routine's
  `root_check` (`remote` by default, `any`, `off`) picks which calls the decision model rates. A call at or
  over `RISK_THRESHOLD`, or with no verdict, waits for the operator. A child or detached run cannot ask, so
  its call is refused.

  - Who is root is **probed on the box** (`rsched/machines/privilege.py`), never inferred from a user
    name, and a login never probed counts as root.
  - What the check has read comes from the transcript, so a resumed leg rebuilds it.
  - While the check is on, a root machine's key reaches only a direct `remote` call. A script that calls
    `remote` would send commands the gate never sees.

### Cost and model limits

- **What a run costs is its volume, never `tokens`** (docs/run-analytics.md, "What a run costs"). `tokens`
  is what a token budget meters and leaves cache traffic out; a subscription reports a `cost` of zero. A
  ranking by either puts the heaviest routines among the cheap ones. Every ranking reads `volume`, and
  `volume: null` is unmeasured, never zero.

- **Dollars come from one source per route** (`endpoints/catalog/prices.py`): a metered route's reported
  bill or its own published price, or a subscription route's list price. What no source publishes stays
  **unpriced**. There is no static table and no guessed rate, because a fallback is a guess that looks
  like a measurement.

  - **Free and unpriced are different.** A route priced at 0 records a notional cost of 0. An unpriced one
    records none, and `model-prices.json` lists it under `unpriced`.
  - `budgets.max_cost` meters the same priced figure (`dollars_spent`, `endpoints/usage.py`). On a
    subscription that is list-price dollars, and on an unpriced model no ceiling binds.

- **A cost reading is bounded, and says what it rests on.** `readmodels/costs/per_run.py` gives the median
  over a routine's last `TYPICAL_WINDOW` runs, and serves the window beside it. The usage stream is never
  rotated, so an unbounded median would keep every figure an old defect wrote. The panel is on the
  routine's development view (`static/views/changes/cost-panel.js`).

- **Cache reads alone cannot tell a working cache from a broken one.** A transport that stops resuming its
  session still reads the static prefix from cache, while it rewrites the whole conversation every turn at
  the higher write rate. Only reads over reads plus writes shows it (`cache_read_share`,
  `endpoints/usage.py`), and a run under the floor raises `cache_read_degraded`. Read it per endpoint too:
  one bad endpoint hides beside healthy ones.

- **The cache gap between two fires is a separate bill** (`readmodels/costs/cache_gap.py`). The provider's
  cache expires between them, so turn 1 rewrites the whole prefix. It is read from each run's transcript,
  because the usage stream cannot separate a cold first write from later ones. A fire whose first turn
  cannot be read stays in the denominator as undetermined, or a partial measurement reads as a complete
  one.

- **An endpoint is a transport and nothing more.** This product configures where a model call goes and what
  pays for it. Whose login serves a model behind the gateway, and whether it is still signed in, are the
  gateway's facts and are not mirrored here. The price is that a dead login shows as failing runs, with no
  warning before.

- **A model's limits are discovered, and belong to the route** (`endpoints/catalog/limits.py`,
  docs/endpoints.md). An endpoint behind a gateway resolves each name to its route and reads that route's
  catalog, because the same model has different windows on different routes.

  - Nothing falls back to a public figure. Unknown stays unknown, and Settings names the miss.
  - The order is the model's own config, the discovered figure, the endpoint's default, the floor.
    Resolution is on the per-turn path and never fetches.
  - A published output figure that merely restates the window is a placeholder, not a maximum
    (`is_placeholder`, `endpoints/catalog/routes.py`), because providers check input plus output against
    the window.

- **The window a run was told must stay true.** It is stated once, at boot, and a fallback may serve a
  model with a far smaller one. A switch that steps down appends a durable note naming both models and both
  windows (`engine/models/substitution.py`). It is measured against the head of the chain and said once
  per smaller window. The prompt is append-only, so a note is the only correction there is.

## Standards

### Files and packages

- **One responsibility per file.** A module boundary follows the responsibility, never a line count.
  `tests/policy/test_file_size.py` holds a 500-line backstop over `src/` and `static/`. The few files over
  it are listed in `tests/policy/size_ratchet.json`, may only shrink, and lose their entry for good once
  under the cap.

- **A package imports only from packages below it.** `LAYERS` (`tests/policy/test_layers.py`) names the
  order, `core` first and `api` last. The imports that still point upward are listed in
  `tests/policy/layers_known.json`, which only shrinks. Without an order, any two packages can come to need
  each other, and neither can then be read or tested alone.

- **Prefer a fitting, maintained package over hand-rolled plumbing**, when the result is both shorter and
  clearer. `paths.atomic_write`, `schema_guard` and `paths.file_lock` stay bespoke on purpose:
  `file_lock` yields `False` on a timeout, so a commit proceeds, where the package raises. A package that
  reaches the daemon's import path is declared and locked one release **ahead** of its importer, because
  the gate runs in the served image.

- **A cross-process file is written atomically**, through `paths.atomic_write` or its JSON and YAML pairs,
  which carry the dump options so no call site can drift. `read_yaml` does **not** swallow errors as
  `read_json` does. Most YAML reads are the first half of a read-modify-write of `routine.yaml`, and a
  default returned for an unparseable file would overwrite the user's config with that default.

- **An append-only stream** uses `paths.append_jsonl` and `paths.read_jsonl`. The writer puts its rows in
  one `write`, so another process's line cannot land inside. The reader splits on the newline byte alone
  and skips a torn row without hiding the rest. The transcript writer and the gate kit keep their own.

### The console's code

- **`static/` is no-build vanilla JavaScript**: no bundler, no Node, no external assets.

- **A new button's action goes through `act()`** (`static/lib/util.js`). It disables the control, awaits the
  call, says the outcome and re-enables in a `finally`, so the re-enable cannot be forgotten. The older
  hand-written sites stay by ruling: most read the response or remount afterwards, which `act()` would
  hide. Convert one only when that file is open for another reason.

- **An export no other `static/` module imports is held shrink-only** (`tests/console/test_static_imports.py`
  over `tests/console/static_export_ratchet.json`). The fix is dropping the `export` keyword, never
  deleting the symbol, which its own module still uses. `tests/support/static_exports.py --update` records
  a shrink and refuses a new offender. A module reached by a namespace or dynamic import is opaque, and is
  left alone.

- **A new tab from a blob URL opens only through `static/components/files/blob-tab.js`.** A `blob:` document
  inherits the page's origin, so an attachment opened directly runs as the console and can read the
  operator's token. `newTabHref` decides: a passive type opens as itself, anything that can carry script
  opens in a sandboxed frame. Whoever mints an object URL revokes it.

- **Third-party browser code is vendored under `vendor/`**, pinned by sha256 in `vendor/SOURCES.md` and
  served from `/vendor`. Only a live artifact's sandboxed frame loads it
  (`static/components/files/live-frame.js`). Nothing under `static/` imports it, because `static/` runs in
  the console's origin, where a library could reach the token. `tests/console/test_live_artifacts.py`
  recomputes every hash.

- **Colour is state**, and comes only from the tokens in `static/styles/tokens.css`: live, waiting on a
  person, failed, caution. Every token is defined for both themes. Two tests hold it:

  - `tests/console/test_stylesheet_tokens.py` checks the inputs: every colour is a token, and the type is
    one family.
  - `tests/console/test_static_class_contract.py` checks the output: every class a module mounts is styled,
    and a state class is reachable from the module that mounts it. A severity class is therefore compound
    (`chip ok`) or scoped by an ancestor, never bare, or a failure renders in the ink of a success.

- **Production and development stay apart.** The rail's Develop group shows how the system is changing. A new
  development reading about a routine joins `#/changes/<slug>`, and the production page carries one line
  that points there (`static/views/routine/dev-line.js`).

### Prose

- **Source says what the code is, never how it came to be.** A docstring or comment states what the thing
  does, the invariant a change must keep, and a one-line why. Dates, run ids, measurements, quotes and
  earlier versions belong in the commit message and the CHANGELOG, which are dated anyway. Narration in the
  source rots silently and invites the next author to add more. A finding or decision id may stand as a
  short pointer.

- **The bounds are machine checks**, because no prompt can guarantee them:

  | bound | held by |
  |---|---|
  | no history markers in `src/` docstrings and comments | `tests/policy/test_prose_history.py`, with a baseline that only shrinks |
  | a test docstring is one paragraph; a CHANGELOG entry is at most 40 lines; `CLAUDE.md` is at most 300 | `tests/policy/test_test_modules.py`, `test_policy.py`, `test_working_docs.py` |

  A new contract gets one line in `CLAUDE.md` and its long form here.

### Tests

- **Tests accompany every module in the same commit, and each is proven**: break the behaviour it names in the
  source and it goes red (docs/testing.md). `ScriptedEndpoint`
  (`tests/support/scripted_endpoint.py`) replays canned actions and is the main engine harness. Anything
  that touches the network hides behind `RSCHED_LIVE_TESTS=1`.

- **A test lives in the folder of what it tests** (docs/testing.md): `tests/<package>/` for a package,
  `tests/ui/<page>/` for a page. Where a file lies is read by the release tools. The merge treats a change to a
  `test_*.py` file as reaching that file alone, and any other change under `tests/` as reaching the whole
  suite. The gate's preflight starts the suite's own browser from the candidate's `tests/support`, and from
  `tests` when an older tree keeps the builder there.

- **A shared builder lives in `tests/support/`**, never in a test module or a conftest, which holds only what
  pytest injects (`tests/policy/test_shared_builders.py`). The merge takes a change to a builder module as
  reaching every test. A helper borrowed from a test module would look like a change to that one file.
  With one caller a helper stays local, and a variant is a keyword argument.

- **`ruff check` and `mypy` are green in every commit, on the full repository.** Ruff selects every rule, and
  each ignore names its reason. The seed trees are excluded and gated otherwise: patterns by
  `rsched/lint/workflows.py`, utils by their header check and selftest, and the dispatcher `util-seed/gu`
  by `tests/seeds/test_dispatcher_seed.py` and `tests/seeds/test_dispatcher_header.py`, because it decides
  the sandbox's inputs.

### Reaching a person

**No engine or daemon path reaches a person by itself.** A message is an explicit util call by the run,
behind a `messaging-*` permission, and a new channel is a new permission plus a util. Browser push
(`daemon/push.py`) is the console's own delivery arm: it shows open decisions and nothing else. See
docs/notifications.md.

## Versioning

`__version__` in `src/rsched/__init__.py` is the single source. Bump the minor on every user-facing
revision, with a matching `## [x.y.z]` header in `CHANGELOG.md` in the same commit
(`tests/policy/test_policy.py`).

**`/api/status` says when the console and the daemon differ** (`web/system/skew.py`). `/static` is served
live from the checkout, while the Python code stays at the build the process booted with, so a release that
lands mid-day puts new JavaScript in front of an old server. Only the server holds both stamps, so it
compares them and the console shows a reload banner. The form that starts a conversation also refuses a
field it does not know (`web/conversations/create.py`), because an older build would otherwise drop the
field in silence. The same skew inside a run is `engine/loop/buildskew.py`.

**The merge holds a candidate to one release** (`deploy/merge-to-main.py`, docs/testing.md): one new header
on top, every header below untouched, and `__version__` declared once.

- **The number is a placeholder.** The merge writes the next minor above main's newest header, and the
  landing date. Only a major is a writer's to choose: a candidate that opens `N+1.0.0` keeps it.
- **It ends cleanly when it fails or is told to stop.** On SIGTERM, SIGHUP or SIGINT it ends its git child,
  puts `main` and the candidate back, and releases the merge lock last. A failed push counts as failed only
  once origin, asked, does not hold the commit. The last line says which of four things is true: nothing had moved, everything was put back, the release landed, or the state is unknown.
- **On "unknown", or after a SIGKILL, read origin's `main`.** A SIGKILL puts nothing back.

## Deploy

The guide is `deploy/DOCKER.md`. This section holds the invariants.

### State

**Every data home is a bind mount**, or it dies with the container on the next recreate. Every container
that writes one writes as the instance's uid (`RSCHED_UID`), because the backup reads the homes as the host
user and one root-owned file fails its home for the night.

**The inventory has one copy**, `deploy/state-paths.sh`, read by both consumers. A second copy is how a data
home goes unbacked. `tests/deploy/test_deploy_state.py` pins it against the compose file. `~/.credentials`
is optional, and neither consumer may treat its absence as a failure.

- `deploy/bundle.sh` writes a migration tarball. **The tarball is not a backup**: every run rewrites the
  homes, so it is stale within minutes.
- `deploy/backup.sh` writes dated snapshots. It is the entry point; its parts are in `deploy/backup/`:
  `settings.sh` (where the tiers go), `attempts.sh` (one row per attempt), `snapshots.sh`, `trim.sh`,
  `said.sh` (what rsync printed on a failed copy, kept whole) and `offbox.sh`.

**No tracked file names a backup target.** `deploy/backup.instance` does, for the unit, the script and
`readmodels/backup_state` alike. A tier without a target fails the night; only an empty `RSCHED_MIRROR=`
switches the off-box one off, because losing that copy must never look like a good backup.

A snapshot hard-links files unchanged since the last one, takes its date only once every home copied, and
is pruned only after a successful run. A single converging mirror would copy damage over the last good
copy. Never edit inside a snapshot: a linked file is one file that every snapshot shares.

**A copy is limited by whether it still moves, never by how long it takes.** Each rsync runs with
`--timeout=STALL_S`, so a copy across which nothing moved is ended as stalled and a slow one runs on. The
unit's `TimeoutStartSec` is the last resort behind it and equals `backup_state.ATTEMPT_BOUND_HOURS`; do not
shorten it into a limit that a healthy copy can meet. A night that recorded its own failure is stale at once.

### Compose

**Every compose command runs bare, from the checkout's root.** The host's file set and profiles are in
`.env`. A file or profile flag replaces that selection for the one command, and a file list drops the
override that carries the host's memory limits (`tests/deploy/test_deploy_selection.py`).

**`docker compose up -d` never reloads code.** The source is bind-mounted, so compose compares only the
config, finds no change and does nothing, and its success says nothing about what is live.

**A relaunch is not guaranteed.** Docker gives up after one failed start, and a missing bind source is enough
to cause one. The sidecars stay up and make the host look alive. Check that every bind source exists first,
in both `.HostConfig.Binds` and `.HostConfig.Mounts`.

### Restarting

**Drop the restart sentinel** `~/routines/.control/restart.request`; the file existing is the whole request.
The daemon exits once nothing has been active for `RESTART_IDLE_S`, and its supervisor starts the new code
(`daemon/restart.py`).

- **It is not a drain.** Runs keep starting meanwhile, and none is killed.
- A run parked on a person defers it without a deadline, so a restart never cuts into a dialogue. A
  detached background task counts as active, because it would not survive the exit.
- A lane holds its next member while a restart is pending and nothing else is active
  (`daemon/lane_chains.py`). The gap between two members is shorter than the idle window, so a chain would
  otherwise hold the restart off for hours.
- `/api/status` shows what it waits for: `restart_requested`, `active_runs` and `active_run_states`.

**A restart from outside gets none of that**: a deploy or a container replacement sends SIGTERM and waits
seconds, not hours. Three things cover it:

1. `rsched drain` **before**: it pauses scheduling, waits for the runs in flight and exits non-zero naming
   what still runs. A run parked on a person is named, not waited for. The pause stays on until
   `rsched drain --resume`. This command is also how a tool outside the package quiesces the
   scheduler (below).
2. `rsched postdeploy` **after**: seven checks of the live instance (the build it serves, the build skew, what
   the zone named UTC means there, whether a run could write the scheduler's own code, the backup's age,
   the owner of the state paths, the model chains). It leaves one row in `.control/postdeploy.jsonl`.
3. **The shutdown mark**: every graceful exit leaves one (`mark_graceful_exit`), so the next boot can tell a
   restart from a crash and re-opens the runs it cut (`daemon/reap/resume.py`). `RESTART_RESUMES` caps
   that, so a boot loop cannot storm. A crash or an OOM is not resumed here, and a parked run keeps its
   durable question.

**An outside tool that must quiesce the scheduler calls `rsched drain` and `rsched drain --resume`; it
never imports the package.** Modules move between releases, the command does not
(`tests/cli/test_drain_interface.py` holds its options, exit codes and JSON keys):

- **Exit codes.** 0 quiet, 1 not quiet (runs still work after `--timeout`, or scheduling was resumed
  during the wait), 2 usage. `docker exec` also exits 1 when the container is down, so a caller that must
  tell "not drained" from "could not ask" passes `--json` and looks for the object on stdout.
- **`--json`.** A drain prints `drained`, `working`, `parked`, `paused_by` and `was_paused`; `--resume` and
  `--status` print `paused` and `paused_by`. Progress stays on stderr.
- **`--holder NAME`.** Two tools may drain at once, so each names itself, and gives the same name with
  `--resume`. The pause ends with its last holder. Without a name the holder is `drain`, which makes a bare
  drain and a bare resume a pair.
- **The operator's pause is his.** A drain waits under it and never lifts it. His pause click over a drain's
  pause makes it his; his resume ends any pause, and a drain still waiting then fails.
- **A drain that died** leaves its pause. `rsched drain --status` and the console's pause notice name the
  holder; the same name with `--resume`, or the console, lifts it. A daemon restart changes none of this:
  the holders are in `.control/pause.holders.json`, beside the sentinel.

A child run does not survive either way. The recovery note reads the dead children's directories and names
each one's last turn and transcript (`daemon/reap/deadchildren.py`), so the leg reads what is there instead
of repeating it.

`docker compose restart rsched` is the blunt form: it ends every running run at once.

### Access and first start

**A fresh deploy is never an open API.** `~/.config/routine-scheduler/config.yaml` is generated with a random
token on first boot (`rsched/config/first_boot.py`), and the first visit goes to Settings until setup is
finished. The console listens on `:8321`; `RSCHED_BIND` and `RSCHED_PORT` override that in a container.

**There are two tokens** (`web/auth.py`). The operator's authorises everything. The routine token, which runs
receive as `RSCHED_API_TOKEN`, reaches no route that changes anything, and `ROUTINE_TOKEN_DENIED_READS`
lists the reads it is refused: directory listings, settings, the daemon's stacks, search across every
routine's transcripts, secret names, the relayed screens, hook activity and the claim judge's record. A
util holds that token inside a jail, and those reads would hand it what the jail withholds. A new mutating
route is sealed by default; **a new read is open to runs until it is listed**.

**The container keeps the host's time zone** (`rsched/config/timezone.py`): the first usable name of `TZ`,
`/etc/timezone` and the `/etc/localtime` link, else UTC. A schedule that names no zone runs in that one.
An image whose service mounts the host's `/etc/localtime` has a regular file there, never the base image's
symlink: Docker mounts through a symlink, onto the zone database's own `UTC` entry
(`tests/deploy/test_container_local_time.py`; the `zone-database` check sees a container it happened to).

**The library repository has no settings surface.** A routine of the instance keeps it in step with its remote.
