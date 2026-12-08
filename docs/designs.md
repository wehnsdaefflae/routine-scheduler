# Designs not yet built

Specs for work that is **decided but unbuilt**. Each entry states the problem from real
evidence, the shape, and the FIRST increment — enough that whoever picks it up is not
re-deriving it. An entry is deleted the moment it ships (its narration moves to the
subsystem doc it belongs to); an entry that stops being wanted is deleted too. Nothing here
describes current behaviour, so nothing here is a reference for how the system works today.

**Who builds from this file.** The `scheduler-builder` routine reads every `## ` heading here at
orient as one of the sources of its queue and deletes the entry in the commit that ships it.
`self-audit`, which keeps the item ledger, gives each entry an `in_progress` decision row whose
detail names this file as where it was decided, so the Items page can see it. Adding an entry
here is therefore an order, not a note: write one only for work that is actually decided, and
delete one the moment it stops being wanted. An OPEN QUESTION never goes here — only the builder
reads this file, so a "Decide: …" entry reached nobody who could answer it (five sat here from
2026-10-01 to 2026-11-05); ask it as a self-audit `D` row, which reaches the Decisions page, and
write the entry once it is answered (`tests/test_policy.py` refuses a question heading).
From 2026-08-26 to 2026-09-22 this file had no reader at all: five entries accumulated and
none was built, the oldest waiting thirty-three days through roughly a hundred and eighty
releases, because the builder's queue could not see it.

Started 2026-08-26 against 0.230.x, on the operator's order to clear the queued design
backlog. An entry headed by an item id answers that Messages-page finding; an entry
decided in conversation before any finding exists says so and carries none.

---

# Handed over from the 0.371.0–0.372.2 review (2026-10-01)

Everything below was PROPOSED by the review of 0.371.0 and the work that built 0.372.0–0.372.2,
and not built there. The operator's orders (2026-10-01): *"the proposed changes all need to go to
self audit or the feature development routine"*, and *"make sure your proposed changes end up with
self audit after the next deploy"*. So each is an entry here — `self-audit` gives it a decision
row, `scheduler-builder` builds it. Entries headed **Decide:** carry a choice that is the
operator's: their FIRST increment is to put the options to the operator on the Decisions page
(`ask_user`, the options and the review's recommendation verbatim) and then build what was chosen —
that ask is the order, not a reason to wait. Ids in parentheses (E1.6, C1.2, …) are the review's
own notes, kept so the trail can be followed.

---


## Files over the size bar (≤ 350 lines)

The bar is ENFORCED since 0.413.0 (F611): `tests/test_file_size.py` ratchets every one of the 107
files already over it to its current length and stops the other 755 from crossing, so this entry
is now about PAYING THE DEBT DOWN, not about noticing it. Measured 2026-10-11 on `c686aa48`:
`engine/loop.py` (453), `engine/window.py` (402), `engine/inbox.py` (398), `static/util.js` (381)
— each has grown since this entry was written, which is what an unenforced standard does.

Split along responsibilities they already have — inbox's filing vs draining, util.js's formatting
vs DOM helpers, window's eviction warning, loop's observe/turn-record helpers. Then run
`python tests/test_file_size.py --update`: a shrink that leaves its ceiling untightened is
permission to re-grow, which is why the gate reports one as a failure.

The 20 worst are all test modules (`test_loop.py` 3268, `test_api.py` 3011, `ui/test_flows.py`
2127) and `static/views.css` (2024); "Shared test builders" below covers the test-helper half.

**First increment.** `engine/inbox.py`, the most imported.

---

## Shared test builders: the last cross-module imports, and conftest under the size bar

Continues the operator's decision "Test helper consolidation" (2026-10-01): that work moved 109
duplicated helpers into `tests/helpers.py`, `tests/ui/helpers.py` and `tests/conftest.py` without
changing a test, and proposed three things it was not scoped to do.

- Helpers still imported from one TEST MODULE into another move into `tests/helpers.py` (or
  conftest, when they need its fixtures). `test_loop`'s four are DONE — `TS`, `_server`, `probe`,
  `_run` and the `_library_permission` they need now live in `tests/scripted_run.py`, their own
  module because `helpers.py` sits at 307 of the 350 bar, and sixteen importers were re-pointed.
  `test_loop_referral`'s are DONE too — `_FakeEndpoint`, `_FakeRegistry`, `_loop`,
  `_refusal_events`, `_as_completion` and the three `Completion` constants now live in
  `tests/loop_endpoints.py`, their own module for the same reason `scripted_run.py` is one
  (`helpers.py` sits at 307 of the 350 bar), and the entry's count was wrong: SIX modules
  imported them, not four — `test_turn_model`, `test_completion_paths`, `test_oversize_prompt`,
  `test_token_calibration`, `test_window_guard` and `test_retry_contract`, all re-pointed, with
  the former owner now a consumer like its siblings (216 → 142 lines). They are NOT scripted-run
  builders: these fakes answer `complete()` call by call and carry no reply script, which is the
  seam that kept them out of `scripted_run.py`.
  `test_run_gate_checks`'s (`use`, `earlier`, `ok_run`) are DONE — they joined
  `tests/gate_admission.py`, and the import that found them (`test_run_gate_written` ->
  `test_run_gate_checks`) was never in any remainder list. `test_deploy_state`'s inventory
  cluster is DONE too, in a new `tests/deploy_state_builders.py` (owner 228 → 158 lines).
  **What remains is a CAMPAIGN, not an increment: 50 cross-module import statements over 32
  owners**, measured over `tests/` rather than read off a list. By owner, largest first:
  `test_reminders` 5 · `test_backup_snapshots` 4 · `tests/ui/test_mobile_nav` 3 · then eleven
  owners at 2 (`test_util_outputs`, `test_oversize_prompt`, `test_ladder_trigger`,
  `test_assists`, `test_token_calibration`, `test_hooks_runtree`, `test_library_watch`,
  `test_reports`, `test_uitest_runner`) and twenty at 1. Keep this shape — owners with counts,
  not a prose list — because it is what made the undercount visible.
  **Why every earlier remainder undercounted, and it is a property of the derivation rather than
  of these files**: a list built by asking which modules import a *named* owner cannot see that
  the owner is itself an importer, so each dissolved owner revealed imports no list had. Derive
  the remainder by measuring every `from test_* import` in the tree, both directions.
  A private helper of one test file should not have a second owner.
- `tests/conftest.py` is 684 lines (574 before the consolidation). Its plain builders — the ones
  that need no fixture — move to `tests/helpers.py`, about 70 import lines; fixtures stay. Since
  F611 that 684 is a frozen CEILING in `tests/size_ratchet.json`, so conftest cannot grow further
  while this is undone, and `tests/helpers.py` (under the bar) may not cross it — the builders
  that move need their own module once it gets close.
- CLAUDE.md's Standards names the helper modules as the home of shared test builders, with the
  rules the consolidation kept — DONE: the Standards bullet names all three homes, forbids a
  cross-module import, and keeps both rules (one caller stays local; a variant is a keyword
  argument, never a "unified" pick).

The gate is the consolidation's: no assertion changes meaning, and both suites collect the same
node ids before and after, each collection attributed to its own tree. (Met for the increment
that dissolved the gate-admission and deploy-state owners: 7,845 node ids, identical sets.)

**Next increment.** `test_reminders`'s five importers, the largest remaining owner, judging the
seam first: into `tests/scripted_run.py` if they are scripted-run builders,
`tests/loop_endpoints.py` if they drive the loop with fake endpoints, their OWN module if the
cluster is one subject (the two most recent increments both needed one, because
`tests/helpers.py` sits at 307 of the 350 bar), and `tests/helpers.py` only if they need neither
and it has room. Then `test_backup_snapshots`'s four, which four sibling backup suites import.

---

## Dependencies and the base image's Debian release (decided 2026-11-05)

The operator approved all four (2026-11-05), each building on its own:

- `psutil` — pid liveness with process create-time for the abort fallback (pid reuse).
- `filelock` — EVALUATE replacing `paths.file_lock` (which raises on timeout); adopt only for a net
  reduction in code and a gain in clarity, else record why not here and delete the line.
- `regex` — match-time limits for reminder patterns, so one catastrophic pattern cannot stall a
  hold check.
- Debian trixie for the three images (bookworm is in LTS) — at the next image refresh.

(`httpx2`, offered in the same question, waits until Starlette requires it.)

**`psutil` is DONE — provisioned in 0.641.0, imported in 0.682.0.** The operator's ordering held:
the lock-only half shipped first because the abort fallback is on the daemon's import path, the
three images were rebuilt, and the importer landed once the served container could import it
(verified rather than assumed). `rsched/pidident.py` reads a process's start time, the engine
records `pid_started` beside the pid, and `abort_process` refuses a pid the kernel has handed to
something else rather than SIGKILLing its group — with a missing stamp read as `unknown`, so
every run recorded earlier stays as abortable as it was. The `try: import psutil` fallback stays
refused on its merits: the abort path is the one place where "I cannot tell if that pid is the
process I think it is" must be trustworthy rather than hedged.

**What REMAINS — three independent lines, none of them started:**
- `filelock` is an EVALUATION, not an adoption: replace `paths.file_lock` (which raises on
  timeout) only for a net reduction in code and a gain in clarity, else record why not here and
  delete the line.
- `regex` for match-time limits on reminder patterns, so one catastrophic pattern cannot stall a
  hold check. The reminder store is the caller; the bound is the design question.
- Debian trixie for the three images, at the next image refresh (bookworm is in LTS).

---

# Decided 2026-10-08, in conversation (the research review)

The operator reviewed twelve research questions on 2026-10-08 and marked each follow-up "now" or
"later". The "now" items shipped that day (goals 0.395.0; effort reaching Claude models 0.396.0;
change measurement, the production/development split and model trials; the document reader).
Everything below is a "later": decided, queued here, no finding behind it. Overlapping asks are
merged into one entry and say which asks they carry.

---

## Engine-recorded deliverables, judge eval sets, and untrusted-content provenance (decided 2026-10-08, in conversation)

Carries the operator's "take the three ideas" (OpenWorker) and items 1, 3 and 5 of "adopt the
list" (Claude Code internals).

**1 · The engine records each run's deliverables.** Today a run NAMES what it produced in prose,
or nothing. At the finish (loopend.finish_run) the engine collects what changed under the run's
`artifacts/` (and declared output folders), plus child hand-back paths, plus files modified since
the run started that the run's own actions wrote — utils and scripts included, not only file
actions. It records them in status.json (`deliverables: [{path, size, kind}]`) and a footer in
result.md; the run page, the dashboard row and the Messages item show them as links. The model
never declares the list (the same split as the engine-indexed archive). A file written outside the
routine's dir gets a "written outside its own folder" row.

**2 · Eval sets for the judge models.** The verifier and the `decide` models judge without ever
being measured. Build a corpus from production records — `disputed` finish-line/goal entries,
`claims_unsupported` deferrals and their re-assertions, labelled by a person on a review page
(agree with the judge / with the run) — kept under `.control/` (it holds transcript text), and a
`RSCHED_LIVE_TESTS=1` run per judge model that must pass before a judge model is switched.

**3 · Untrusted-content provenance.** Utils declare in their header that they bring in outside
content (`ingests: web|mail|…`). The first OUTBOUND action after such content entered the run
(messaging, publishing, a push, a `shell` with network) is HELD once through the existing hold
seam (engine/hold.py, a new source) and the outcome counted like a reminder's tally; promote it to
an access request only if the counts justify it.

**First increment.** Item 1 (deliverables in status.json + the run page links), with tests; items
2 and 3 are their own commits after it.

---

## Interactive diagrams in a conversation: sandboxed live artifacts (decided 2026-10-08, in conversation)

**Problem.** The operator wants interactive charts and diagrams inside a conversation. Flint (the
first candidate) is a 0.x compiler that still needs Vega (≈380 KB gz) and would be the first
third-party JavaScript in `static/`, running in the console's own origin.

**Shape.** A LIVE ARTIFACT: the run writes a self-contained HTML document (`artifacts/<name>.live.html`)
or a fenced ```` ```live ```` block in a reply, and the console renders it INLINE in the chat inside
a sandboxed iframe (`sandbox="allow-scripts"`, no `allow-same-origin`: an opaque origin with no
access to the console, its token or its storage) sized to its content via postMessage. A small set
of VENDORED libraries (Mermaid for diagrams, Vega-Lite for charts, a graph layout lib) is served
from a separate static path the iframe may load, pinned by sha256 in a SOURCES file — third-party
code never executes in the console's origin. The setting `charts: on|off` (per routine or
conversation) only adds one prompt line teaching the form; rendering is always on, so old
transcripts look the same. Errors render as a card with the source. The artifacts panel renders
the same files full-size. Flint can become one of the vendored compilers later, behind the same
sandbox.

**First increment.** The sandboxed inline renderer for `.live.html` artifacts and ```live fences
with Mermaid vendored; a browser test proving the iframe cannot read `localStorage` or call the API;
the prompt line behind the setting; docs/conversations.md.

**SHIPPED 0.685.0: the whole first increment.** `static/components/liveframe.js` renders both
forms in an `allow-scripts`-only frame (no `allow-same-origin`, so an opaque origin), sized by
postMessage, with an error card carrying the source when a frame cannot draw. `md.js` now keeps a
fence's info string as `pre[data-lang]`, which is what lets a ```live fence leave the code path.
Mermaid 11.4.1 is vendored under `vendor/`, pinned by sha256 in `vendor/SOURCES.md` and served
from its own `/vendor` mount — never under `static/` — with tests recomputing every hash from the
bytes on disk and refusing a copy under `static/` or any `static/` module importing `/vendor`. The
`charts` field adds one prompt line and is classified as BEHAVIOUR. The browser test proves the
sandbox by BEHAVIOUR: a probe document tries `localStorage` and `/api/status` and must report both
blocked — proven red-first by removing the `sandbox` attribute, which makes it report the
operator's token and the API's own JSON.

**What REMAINS.** (1) Vega-Lite for charts and the graph-layout library — this order's Shape names
three vendored libraries and only Mermaid ships. (2) The artifacts panel's full-size rendering: a
`.live.html` there still takes the pre-existing `ext === "html"` sandboxed-iframe path, which is
safe but is not the live renderer. (3) Flint as one of the vendored compilers, which this order
always placed "later, behind the same sandbox". (4) No UI toggle for `charts` — it is
`routine.yaml`-only, and which settings surface should carry it is a decision rather than a build.
NOTE for whoever takes (1): `CLAUDE.md` is now exactly at its 300-line ceiling, so a new contract
line needs either a raised `CLAUDE_MD_MAX` or a line moved into `docs/contracts.md`.

---

## Change contracts and a `recurred` status (decided 2026-10-08, in conversation)

Carries the operator's "add the `expect` and `recurred`" and "change contracts for recipe edits".

**Problem.** Since the change-measurement release every change is judged automatically from its
runs (readmodels/change_effects.py), but only on general signals. A change made to fix ONE thing
(a Done-when line unmet, a health-event kind, an error class) is never checked against that thing,
and a finding closes as `addressed` the moment its fix ships — nothing says when it came back.

**Shape.** Every proposer that changes behaviour — routine-improver and revise-recipe edits,
rules-review revisions, accepted config patches, scheduler-builder releases, util patches — writes
an `expect` contract beside the change: `{change, component, targets: <a signature: health event
kind | error class | done-when line | signal name>, direction, runs: N, rollback: <commit>}` (the
routine's `state/changes.jsonl`, a library-level file for rules and releases). A read model scores
each contract once N runs have run on the changed key: `confirmed`, `no_effect`, `regressed`,
`underexposed` — reading the targeted signature in the runs AFTER against BEFORE, beside the
general verdict. The item ledger gains a `recurred` status: an `addressed` finding whose signature
reappears after its fix shipped is reopened as `recurred` (docs/items.md precedence), and a
`no_effect`/`regressed` contract is fed back to the proposer that wrote it (its digest) as a
rejected-edit record (SkillOpt's buffer).

**First increment.** The contract file shape and writer helper, the scoring read model with
back-tests on the 27 shipped rows of scheduler-builder's `state/shipped.jsonl`, and one proposer
(routine-improver) writing contracts.

**SHIPPED 0.680.0: the shape, the writer and the scorer, served.** `changecontracts.py` writes
the record into the routine's own `state/changes.jsonl` with its targets validated against the
vocabularies that already exist; `readmodels/change_contracts.score()` reads the targeted
signature before against the runs of the changed key after, worst target deciding, with the
general verdict beside it; `GET /api/changes/{slug}` carries it. Back-tested over real shipped
release rows.

**What REMAINS.** (1) The increment's third part — ONE PROPOSER writing contracts. No proposer
writes one yet, so the layer is live and unexercised; routine-improver's recipe is outside this
repo and only that routine may edit it, which makes this a hand-off rather than a build.
(2) The `recurred` item-ledger status, and feeding a `no_effect`/`regressed` contract back to the
proposer that wrote it — both this order's Shape and neither in the first increment.
**`recurred` was taken up and NOT built, and the reason is a precondition rather than a
difficulty.** The status needs a finding's SIGNATURE, and the Shape gets that word from this
order's own sibling half, where a signature is exactly one of `friction:<sig>` / `health:<event>`
/ `signal:<name>` (`changecontracts.target_problem`). Measured over the 1,005 findings and 328
decisions the live ledger holds: a finding row carries `id`, `title`, `detail`, `evidence`,
`severity`, `status`, `owner`, `refs` and nothing else — no row carries a target field, and 0
carry an explicit `<kind>:<name>` anywhere in their prose. Deriving one from the prose instead is
not available either: 347 rows mention a bare vocabulary token and 128 of those mention two or
more, the tokens being ordinary English (`failed`, `partial`, `turns`), and recovering an item's
state from its prose is what `docs/items.md` forbids outright. That leaves the one join that does
not guess — finding id → the `items` of the `state/shipped.jsonl` row that shipped its fix → that
row's `commit` → the contract whose `change` is that commit → its `targets` — and its far side is
empty: 218 of 236 shipped rows carry both a commit and item ids (403 ids, 157 of them findings),
against **0 contracts on disk and no caller of `write_contract` anywhere**, which is this entry's
own remaining part (1). So `recurred` is BLOCKED ON (1), not merely later than it.
Defining recurrence some other way was weighed and refused. The ledger-transition reading — a row
recorded `addressed` and later recorded live again — needs no signature and is readable off the
hook stream, but it has no producer: `self-audit`'s own `write-report` stage handles exactly this
case as `shipped_but_live` and instructs the run to "close it `addressed` unless you can say why
it was reopened", and precedence rule 1 makes that report status the authority a derived status
may not overrule. It also has no instances — folding every `item` hook gives 11 recorded status
changes in all, every one forward (`open`→`in_progress`→`addressed`), and 0 ids recorded closed
and then live again; the honest bound on that zero is that the stream's item history begins at the
one-shot pre-stream seed (1,432 of 2,129 entry hooks share that instant), so only the days since
it are a real history. And the cheap reading — live after a changelog row named it — is a false
positive by construction: 26 ids qualify, 21 of them decisions, and not one had ever left the
report, so none of them was ever closed to come back from.
What the next increment needs FIRST is therefore (1): one proposer writing contracts, with the
contract carrying the item ids it closes so the signature is a stored fact rather than a join
through a release row. `recurred` is a short change once a finding has a signature to reappear.
(3) `SHARE_MOVE = 0.5` is reasoned, not calibrated, and a target whose vocabulary entry is
younger than the before-side reads 0.0 there rather than unknown — so a contract about a
brand-new event reads `confirmed` against zeros. Calibrating that wants real contracts first,
i.e. (1).

---

## routine-improver waits for evidence before it edits again (decided 2026-10-08, in conversation)

**Problem.** The median recipe version gets 2 runs and only 14% of recipe changes had ≥3 runs on
both sides, so most changes can never be judged (`too few runs`).

**Shape.** routine-improver may not edit a routine whose CURRENT recipe version has fewer than 3–5
runs (read from the change-effects read model: the newest change's `runs_after`), unless it is
repairing a failed run; and it applies ONE capped batch of edits per visit. The read model exposes
an `evaluable` flag per routine. Target: the share of evaluable recipe changes from 14% to > 60%
with tokens per ok run no worse.

**First increment.** The `evaluable` flag, the recipe change in routine-improver's lens stages, and
a measurement after two weeks.

**The `evaluable` flag is SHIPPED** — `change_effects.evaluable`, served on
`GET /api/changes/{slug}` as `{recipe_commit, runs_on_recipe, min_runs, evaluable,
newest_change}`, with the reading documented in docs/run-analytics.md. One correction to the
shape above, made because the code had to be right rather than faithful: it counts runs on the
recipe COMMIT the routine's git history currently names, not "the newest change's `runs_after`"
as this entry suggested — a change is a boundary in the whole behaviour key, so a model switch or
a rule revision opens a new window while the recipe stands unedited, and `runs_after` would
report a freshly measured recipe as unmeasured. Both figures are served, so a caller sees the
confounder. What REMAINS of this increment: the recipe change in routine-improver's own lens
stages (its recipe, which only that routine may edit — it reads the flag when it next fires), and
the measurement after two weeks (the share of evaluable recipe changes, 14% → >60% target, with
tokens per ok run no worse).

---

## Library rule revisions tested on past decision points before approval (decided 2026-10-08, in conversation)

**Problem.** A rule revision reaches 30–136 routines at once and is judged only after the fact.

**Shape.** For a candidate rule text, rebuild past runs up to chosen turns
(`history.replay_messages` + `rewind.cut_index_for_turn`), swap in the candidate text, and make one
model call per decision point: HELD-IN points are turns where the failure the revision targets
happened (the action should change), HELD-OUT points are ok decisions from other holders (the
action should not get worse). The result rides rules-review's `rule_confirm` request so the
operator approves with evidence. Limits stated in the result: single-step, the world has moved on
since the trace, judging actions is itself fuzzy, `runs/` keeps 30 runs per routine.

**First increment.** The replay harness as a library util callable by rules-review, run on the
last three rule revisions to see whether it would have predicted their measured effect (the change
read model now has that ground truth).

**THE HARNESS SHIPPED 0.681.0**, as `rsched rule-replay <slug> <candidate-file> --points FILE
[--baseline] [--dry-run] [--json]`: `engine/rulereplay.py` is the pure half (events plus the
leg's recorded prompt in, the model call injected, the two arms judged apart) and
`cli_rulereplay.py` the only half that reads a home or calls a model.

The finding that shaped it: rule prose is NOT in the composed system prompt — a rule reaches a
run only through its own `read_rule` observation, whose renderer interpolates the content — so
the candidate is swapped into the archived EVENT rows and the engine's own renderer places it. A
run that never read the rule is `unknown`, never a pass. Decidability is a property of the
(rule, run) pair: `--dry-run` surveys it with no model call, and measured on this instance it is
0 of 12 for a rule those runs never read against 6 of 6 for points after a real `ask-policy`
read, over the 174 of 717 archived runs that carry a rule read at all.

**What REMAINS.** (1) The MEASUREMENT this entry asks for — replaying the last three rule
revisions to see whether the harness would have predicted their measured effect. It needs real
model calls over real archived runs; the decidability survey above is its precondition and the
call is spelled out in the shipping commit. (2) The LIBRARY UTIL wrapper: a new global util is
the operator's approval to give, so the capability ships as a module plus a CLI, which is the
same capability for the same callers. (3) Four questions for him, none blocking: whether the
util wrapper is wanted; who chooses the held-in points; which model answers a replayed point;
and whether the result auto-rides `rule_confirm` as the entry's Shape suggests. (4) The
comparison is `actionschema.canon` and UNDER-reports change — a summary-only rewrite reads
unchanged — which is pinned as a test rather than hidden.

---

## Stage exit checks: deterministic sensors before the LLM verifier (decided 2026-10-08, in conversation)

Carries "stage exit checks" and item 2 of "adopt the list".

**Problem.** A `met` claim is checked only by an LLM reading a transcript tail (fail-open) and the
"producing stage never entered" proxy. Stage inputs/outputs exist only as free prose
(workflows/pipeline.py), and recipes write checks in prose ("state/signal.json dated TODAY is the
proof it ran").

**SHIPPED 0.676.0 — the ENGINE half, whole.** `engine/exitchecks.py` with all three declared
check kinds (`written_this_run` off the run's own file record, children included; `state` with
`equals: today` against the run's date; `script` through the run's ordinary jailed script path),
read from a stage module's `outputs:` frontmatter with the library's lenient parser, and wired
into `finishgate.check_finish` as its OWN ladder rung (`checks_failed`, declared in
`engine/finish_rungs.py`) immediately before `verifier.refuted`, sharing the one-challenge-per-line
ledger. `binding: true` turns a re-asserted `met` into `unmet (check failed)`. The run gate's one
rule is enforced and tested: a check refutes only when it KNOWS the output is missing. 22 guards,
11 proven red-first. Documented in `docs/contracts.md` beside the verifier.

**What REMAINS.** (1) Patterns gain an optional `CHECKS` literal the lint validates, and
materialization (`workflows/adapt.py`) carries it into the generated stage frontmatter — so a new
routine is born with its checks rather than having them hand-added. (2) ADOPTION by a real
recipe: no stage module in the fleet declares `outputs:` yet, so the layer is live and inert, and
the recipes it would serve are outside scheduler-builder's writable roots — each routine adds the
block when it next revises that stage (llmsectest-weekday was the entry's first candidate).
(3) The MEASUREMENT the entry asks for — false `met`s caught and verifier calls saved — is only
answerable after (2), since nothing can fire until a stage declares something.

---

## Offline replay of the engine's gates over archived transcripts (decided 2026-10-08, in conversation)

**Shape.** A library util (or a self-audit stage) that replays exit checks, reminder regexes, rule
assist predicates and the verifier prompt over archived transcripts and reports what each would
have done — the regression suite for a harness change. It cannot live in tests/ (production_guard
forbids reading the live homes).

**The FIRST INCREMENT SHIPPED (0.680.0): reminder regexes and exit checks, pure, no model.**
`rsched gate-replay <routine> [--runs N] [--regex KIND=PATTERN] [--json]`, with the logic in
`engine/gatereplay.py` calling the real engines (`actionschema.canon`,
`observations.format_observation`, `reminders.matching`, `exitchecks.KINDS`) rather than restating
them, and only the thin CLI reading a home — which is what keeps the logic testable under
production_guard. A candidate pattern replays before it is curated anywhere, which is the
regression use this order named.

**What REMAINS.** (1) The verifier on a sampled set — the model half, deliberately after the pure
one. (2) Rule assist predicates, which this increment does not replay. (3) `state` and `script`
exit checks come back `unknown` rather than replayed, because the archive cannot know what a
state file held or what a script would have exited; making them decidable means snapshotting
their inputs at run time, which is a change to what a run RECORDS and so a decision rather than a
build. (4) Whether this becomes a self-audit stage as well as a CLI, which the entry left open.

---

## A generic pattern: autoresearch-a-method (decided 2026-10-08, in conversation)

**Problem.** claudini (romovpa/claudini) hill-climbs code against a fixed evaluator with an outer
loop around Claude Code. The same shape fits many jobs here — not only LLM attack research: any
METHOD with a measurable score (a prompt, a heuristic, a scheduler policy, a trading or betting
model on a backtest, SQL or build performance, a model's hyperparameters).

**Shape.** A library workflow pattern `autoresearch-a-method`: one run = one iteration; the
schedule replaces `/loop`, LEDGER and `.memory/` replace AGENT_LOG. Stages: orient · collect
(script: poll machine tickets / results) · score (script: leaderboard over a TRAIN and a held-out
VALIDATION split; flags train↑ with validation flat = reward hacking) · audit (script: AST/static
checks for the method's forbidden moves — overriding the evaluator, seed fishing, reading results)
· design (the one judgment stage; optional parallel `spawn` of 2–3 variants) · implement
(`write_file` + `then_script` audit and smoke test) · submit (machine queue) · record. DONE_WHEN
d1–d4 (every ticket collected or running; each collected version scored on both splits; one new
version audited, smoke-tested, committed and submitted; the ledger names the idea and what to try
next). The finish line is run-judged ("beats the best baseline's validation score by X") plus an
`until`. NEVER: tune on the validation split; change the evaluator. A reminder holds any
submission naming the validation split; the run gate skips a fire when no ticket finished.

**First increment.** The pattern file (lint-green), one worked example in docs/examples.md, and a
first routine on predator's GPU for the GPT-2 demo track (its 6 GB only fits that).

**SHIPPED 0.680.0: the pattern file and the worked example.**
`library-seed/workflows/autoresearch-a-method.py` carries the stages, DONE_WHEN d1-d4, the
two-split discipline with the reward-hacking flag, the frozen evaluator and the forbidden-move
check, plus the gate skip while every ticket runs; `docs/examples.md` §5 is the worked example.

**What REMAINS.** (1) The first ROUTINE on predator's GPU — only the operator creates a routine,
so the pattern is lint-green and has never been exercised by a real fire. (2) Three parts of the
Shape have no field in a pattern file and are therefore STATED rather than enforced, and they
bind only once a routine exists: the run-judged finish line and its margin X, the `## Never`
lines, and the reminder that holds a submission naming the held-out split. (3) Open for the
operator: that margin, whether the reminder is a library doc or routine-local, and whether this
workflow ever gets a settings pattern.

---

## The D289 attention block: render the seven classes where the operator reads (decided 2026-11-21, code review)

**Decided by the operator 2026-11-21 (code review), no finding.** He kept
`readmodels/attention.py` and ordered its renderer built. D289 (answered 2026-11-14) is the
decision it serves: *"Lead with the seven classes as a labelled block at the top, narrative below
it"*, on the surfaces R3365 named — Decisions rows, routine cards, run summaries and the
finish-summary rendering — under his requirement that every row be self-contained (*"worst case
scenario is content i need to know about being referenced only by an identifier"*).

**Problem.** 0.547.0 shipped the CLASSIFICATION and nothing else: `attention.classify_run`
returns a run's rows in his order (a)…(g), each with `text` and `detail`, and no route, read model
or `static/` module calls it — its own docstring says "the labelled block's layout is the next
increment and reads this". Two further gaps are in the module as it stands:

- **The MARKED half has no writer.** `_marked` reads `status.json`'s `attention` list for classes
  (c) communication, (f) pivot and (g) dead-end, and nothing writes that key: zero `status.json`
  files fleet-wide carried it on 2026-11-19 (self-audit's deep sweep). Three of his seven classes
  can therefore never appear.
- **The (b) fold re-reads the whole health stream per run.** `_events` opens
  `.control/health-events.jsonl` on every `classify_run` call; the docstring's "a caller folding
  many runs reads the stream once" is not yet true. A routine-card surface folding one run per
  routine would read the stream once per card on every refresh.

**Shape.**

- **One read model, one fold.** `readmodels/attention.py` gains `attention_for_runs(home,
  run_dirs)`: the stream is read ONCE and grouped by `run_id`, then each run is classified with
  its group (`_events` takes the pre-grouped rows instead of a path). Memoized on a stat
  fingerprint of the stream and the run dirs' `status.json` through `readmodels/memo`, single
  flight, because the routine cards refresh on `run_*` bus events.
- **Served where the narrative already is.** `GET /api/runs/{run_id}` (`api_runs.run_detail`)
  adds `attention: [...]` for that run; the routine list (`/api/routines`, whose `last_run` feeds
  `static/views/dashboard-rows.js`) adds `last_run.attention`; the Decisions read
  (`web/decisions_read`) adds the asking run's rows to each record. No new endpoint: each surface
  already fetches the record the block belongs to.
- **One renderer.** `static/components/attention-block.js` renders the rows as a labelled block —
  one line per row, the class label from `CLASSES` (`a context to decide`, `b unexpected event`,
  …), `text`, then `detail` in the reading face below it, `×N` for an event row's
  `occurrences` — in the order the server sent (his order; never re-sorted client-side). Empty
  rows render nothing at all, so a run with nothing for him reads exactly as today. Mounted:
  above the summary in the run page's `finish-banner` (`components/transcript.js`), above
  `lr-sum` on each routine card (compact: label + text, `detail` in the hover), and at the head
  of each Decisions card's context. The narrative stays below, unchanged.
- **The marked half gets its writer.** `finish` takes an optional `attention` field: a list of
  `{class, text, detail}` restricted to `MARKED` (`c`, `f`, `g`), validated at the action seam
  (an unknown or derived class is refused in the observation, the same rule `_marked` applies on
  read), and `loopend.finish_run` writes it to `status.json` beside `goals`. The schema text is
  paid for under the shrink-only prompt budget (`tests/prompt_budget.json`) by cutting the same
  number of characters elsewhere in the always-on contract, or the ceiling is raised by hand with
  the reason in the commit. `docs/prompt-anatomy.md` and `tests/test_prompt_anatomy.py` move with
  it.

**First increment — SHIPPED in 0.587.0.** `attention_for_runs` with the one-pass stream fold and
its memo, `attention` on `GET /api/runs/{run_id}`, and `attention-block.js` at the head of the
run page's narrative column, with the fold's fast tests (one stream read for N runs, rows
identical to `classify_run`) and the browser test (a run with a met goal, a partial finish and a
pending ask shows the block above the summary; a run with none shows no block at all). It cost a
sixth stylesheet and moved `waitingLabel` into its own module, because `views.css` and `run.js`
were both at their ceilings.

**Second increment — SHIPPED in 0.667.0.** The routines list: `last_run.attention` on
`/api/routines`, folded once for every card, and `components/attention-compact.js` in BOTH
registers. That "both" is the increment's own finding — the page opens on the TABLE (`viewMode`
starts as `"list"`; the card is behind a button), so the entry's "on each card" would have left
the strip invisible until he opted in. It cost a split: `api_routines.py` crossed the size bar, so
the dashboard grid is `api_routine_cards.py` now.

**What remains, in this order.** The Decisions rows (the asking run's rows in each record's
context), and the `finish.attention` field — whose schema text costs always-on prompt budget and
must be paid for by cutting the same number of characters elsewhere, or by re-locking
`tests/prompt_budget.json` by hand with the reason in the commit. This entry stays until both
have shipped.

---

## Detach: say when to use it, show it in the rail, let the operator start one (decided 2026-11-21, code review)

**Decided by the operator 2026-11-21 (code review), no finding.** He kept `detach` and ordered it
pushed harder: (1) the conversation-side copy tells a conversation to detach work that will
outlast the reply — long builds, sweeps, waits — instead of blocking on it or abandoning it,
paid for within the shrink-only prompt budget; (2) detached tasks visible in the conversation rail
with live status and their delivery; (3) the operator can start one explicitly from the composer.

**Problem.**

1. **The copy describes the kind but not the moment.** The `detach` bullet
   (`engine/kindprose.KIND_PROSE`, 687 characters, offered only to a ROOT conversation —
   `engine/loopsetup.py` adds the kind for `runkind.is_root_conversation` alone) names "a large
   scrape, a bulk conversion, a slow build" and ends "only for jobs too long to finish in this
   reply — otherwise do the work directly". It never names the two failure shapes the operator
   sees: a reply that BLOCKS on a long wait (a `wait`/poll loop, a build it sits through) and a
   reply that ABANDONS the work ("I've started it, check back later" with nothing running).
   `tests/test_prompt_budget.py` composes a ROUTINE, so the conversation's own copy of the
   contract is not under the shrink-only ceiling at all.
2. **The rail shows tasks only partly.** `static/views/conversations.js` already has a
   `background` rail section, hidden until a task exists, with a state chip, the label and a
   cancel button — refreshed by a 15 s poll, not by the run's events, and the row's `delivered`
   flag (served by `api_background.list_background_rows`) is never rendered: whether a finished
   task's result reached the conversation, and where its files landed
   (`artifacts/from-bg-<taskid>/`), is invisible.
3. **No way for the operator to start one.** `POST /api/conversations/{slug}/background`
   (`api_background.launch_background`, prompt + label) exists "so a human (or a test) can launch
   one directly", and nothing in `static/` calls it.

**Shape.**

1. **The copy names the moment, at no net cost.** Rewrite the `detach` bullet to lead with the
   rule — work that will outlast this reply (a long build or test run, a sweep over many items, a
   wait on something external) is DETACHED, never waited out in the reply and never left
   unstarted with a promise — and drop the clauses that restate the kind's mechanics the schema
   already carries. The new bullet may not be longer than 687 characters. Extend
   `tests/test_prompt_budget.py` with a `conversation` measurement (a root conversation's
   composed contract, seeded at its current size in `tests/prompt_budget.json`) so the
   conversation-side copy is held to the same shrink-only rule from now on.
   `docs/prompt-anatomy.md` and `tests/test_prompt_anatomy.py` move with the wording.
2. **The rail section, live and with its delivery.** The `background` section refreshes on
   `run_started` / `run_finished` bus events whose run id belongs to one of this conversation's
   task slugs instead of the 15 s poll (the poll's content-armed timer goes). Each row adds:
   elapsed time while live; on a terminal task, "delivered" (or "awaiting delivery") from the
   `delivered` flag; a link to the task's own run page (`#/run/<run_id>`); and, once delivered,
   the landed files under `artifacts/from-bg-<taskid>/` as links into the artifacts panel. The
   delivery itself renders in the chat as the hand-back card the branches order defines for
   `via: branch`, with `via: background` — never as a user bubble.
3. **Start one from the composer.** A "⇥ background" button beside send: it takes the composer's
   text as the task prompt (first line as the label, editable in a one-field dialog) and posts it
   to the existing `POST /api/conversations/{slug}/background`. The task appears in the rail at
   once; the conversation's own reply is not started — a person delegating a job is not a person
   asking the assistant something.

**First increment.** Point 3 and point 2 together (the button, the live rail with delivery and
links), with a browser test that a composer-started task appears in the rail, goes live, and
after delivery shows "delivered" and its file link. Point 1 — the copy and the `conversation`
budget measurement — is the second commit.
