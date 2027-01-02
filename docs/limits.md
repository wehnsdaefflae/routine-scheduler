# Known limits — what a release said it does NOT cover

A release entry often names what it leaves uncovered. That is honest, but the CHANGELOG addresses
nobody: it is a record, not an inbox. A limit gets fixed when it is addressed to someone. This file is
the inbox for the limits that have no other one: **known, undecided and unbuilt**.

### What belongs here, and what does not

| the thing | where it goes |
|---|---|
| a defect someone owns | a **report**, named in the release entry: `Not fixed, reported as R2844` |
| a judgement, not a defect | a **decision or question**, named there: `raised as D291`, `Still open: q-20260912-121159-40` |
| decided but unbuilt | an entry in **[`docs/designs.md`](designs.md)**, whose entries are orders |
| known, undecided, unbuilt | **an entry here** |
| nobody will ever build it | `Accepted permanently: <reason>` in the release entry itself |

An entry **graduates** to `docs/designs.md` when somebody decides it. When it stops being true it is
closed (see [Closed limits](#closed-limits) for what that means here).

### The declaration vocabulary

A release declares a limit with one of: `Known limit`, `Known limits`, `Still open:`, `Not fixed`,
`Not measured`, `is NOT built`, or a bullet under a `Known gaps in this release` heading.
`tests/docs/test_limits_md.py` finds exactly those words in the CHANGELOG and requires one of the
dispositions above for each. A limit written in other words is not caught. A marker quoted as a
`code token` is prose about this convention and declares nothing.

### The shape of an entry

Each entry is a `##` heading and six fields, all required:

| field | content |
|---|---|
| **Not covered** | what the code does not do |
| **Evidence** | how that is known |
| **Declared** | the release and date whose entry said so |
| **Clause** | a verbatim fragment of that entry, at least 25 characters. It joins the two |
| **Would matter when** | the line that tells a reader whether to care |
| **Disposition** | what is being done, or that nothing is |

The check works in both directions. An entry whose fragment no longer appears in its release is reported
too.

### Closed limits

A CHANGELOG clause without a disposition of its own needs its entry here for as long as the clause
stands, so an entry whose limit is gone cannot simply be deleted. It moves to the end of this page and
its disposition says what closed it.

---

## A run's scratch folder has no size cap, and a command with no run behind it still has the host's /tmp

- **Not covered:** two things the scratch folder leaves as they were. Nothing measures what a run keeps in its `.scratch/<token>/`, so the folder itself has no cap. And a command the daemon runs with no run behind it (a util selftest, a run gate's check, a dependency install) has no scratch folder, so its jail opens the host's `/tmp` and `/var/tmp` as before.
- **Evidence:** `core/scratch.py` creates and removes the folder and measures nothing; `sandbox.temporary` returns `HOST_TMP` when `scratch.current()` is None; `diskfloor.watch` returns None there too.
- **Declared:** 2.28.0 (2027-01-01)
- **Clause:** "the scratch folder has no size cap, so a run can fill the disk"
- **Would matter when:** a daemon-side command writes something large on a host whose `/tmp` is kept in memory. The first half no longer lets a run fill the disk: see the disposition.
- **Disposition:** the cap is not being built, by the operator's decision, and the disk floor does its work instead (`core/diskfloor.py`): a run's command that fills the routines' disk under its floor is ended, whatever folder it writes. The reason first given here, that nothing piles up, did not hold for a conversation, whose folder stays until a day after it last took up work. What a routine has piled up is named to the operator before the floor is reached (`daemon/watches/data_held.py`). The daemon-side half is undecided: it is closed by giving the daemon a `TMPDIR` on disk, which is a deploy setting nobody has chosen.

## The disk floor watches two filesystems, and only while a run's command runs

- **Not covered:** three ways a run can still fill a disk. A folder it was granted on a filesystem that is neither its routine's nor the one its command starts in is not measured. What a command writes inside the virtual machine lands in the machine's disk, which is not measured from inside it. And the engine's own file actions (`write_file`, a converted document, a spilled output) are not commands, so nothing watches them. Besides, the floor measures the disk and not the run: on a disk another program is filling, it can end a command that writes little.
- **Evidence:** `diskfloor.watch` builds its `Watch` from `scratch.current()` and the command's `cwd` alone; only `process.run_jailed` calls it.
- **Declared:** 2.31.0 (2027-01-02)
- **Clause:** "the floor watches the filesystem of the run's scratch folder and the one its command starts in"
- **Would matter when:** a routine downloads into a granted folder on another drive from a start directory elsewhere, a machine routine fills the machine's disk, or a run writes a very large file through a file action.
- **Disposition:** undecided. The first needs the jail's write roots handed to the seam; the second a measurement inside the machine; the third is bounded by what one action can carry.

## The data warning counts a routine's own directory and scratch folders, once an hour

- **Not covered:** what a routine holds elsewhere. A shared store under `.control/group-stores/`, a folder it was granted outside its directory and the virtual machine's disk are counted for nobody. A disk that fills between two hourly looks is named only afterwards; the disk floor is what stops it. And the warning removes nothing: a conversation nobody returns to keeps what it holds until a person deletes it.
- **Evidence:** `data_held._measure` walks the routine's directory and `scratch.folder` of each of its runs and nothing else; `DataWatch.CHECK_EVERY_S` is an hour; no caller of `data_held` deletes.
- **Declared:** 2.33.0 (2027-01-02)
- **Clause:** "the warning counts a routine's own directory and the scratch folders of its runs"
- **Would matter when:** several routines fill one shared store, a routine downloads into a granted folder, or the disk is small enough to fill inside an hour.
- **Disposition:** undecided. A shared store has no single owner to name; a granted folder would need its size attributed to every routine that holds the grant.

## An artifact snapshot tells an unchanged file by size and modification time

- **Not covered:** a deliverable rewritten in place to the same size with its old modification time put back. It is taken for the file the last snapshot holds, so that snapshot's version is what a rewind restores.
- **Evidence:** `artifact_snapshots._unchanged` compares `st_size` and `st_mtime_ns` and reads no content.
- **Declared:** 2.34.0 (2027-01-02)
- **Clause:** "an unchanged file is told by its size and modification time, never by its content"
- **Would matter when:** a tool writes a deliverable with a preserved timestamp (an archive unpacked over it, a copy with `-p`) to exactly the old size.
- **Disposition:** undecided. Reading every file's content at every reply is the cost the change removed.

## A leftover process is not ended under run-once, inside a machine, or with guard and mark both lost

- **Not covered:** three places a process a run left running is not ended. `rsched run-once` calls `run_routine` without the guard. A routine with `isolation: vm` runs its commands inside its machine, where neither the guard's lineage nor the reap's search looks. A process started with a fresh environment carries no run mark, so the reap misses it in the one case it exists for, a SIGKILL that took the guard with the engine.
- **Evidence:** `cli/run.py` calls `runguard.stand_guard` only in `cmd_engine_run`; `core/leftovers.py` reads `/proc` of the engine's own host; `leftovers.marked` selects on `RSCHED_RUN` alone.
- **Declared:** 2.27.0 (2027-01-01)
- **Clause:** "`rsched run-once` puts no guard above itself, a process left inside the machine of an `isolation: vm` routine is not looked for, and a leftover that dropped its environment is missed by the reap when the guard was killed too"
- **Would matter when:** a person tests a routine with `run-once` and finds its server still up; a machine fills with servers its routine's runs started; or an engine is killed hard while a util that scrubs its child's environment holds a session.
- **Disposition:** undecided. `run-once` would need the same split in a process a person's terminal owns; a machine needs the sweep run inside it; the third is closed only by a cgroup per run, which the container does not allow.

## F790's guard is green-only, never seen to fail

- **Not covered:** the assertion that `apply it` is disabled while the edit box of a proposed recipe revision is open has never been observed to fail (`tests/ui/decisions/test_recipe_card.py`).
- **Evidence:** the release that added it says so.
- **Declared:** 0.471.0 (2026-10-28)
- **Clause:** "is green-only, not red-first"
- **Would matter when:** somebody edits that control's lifecycle. A guard that cannot fail protects nothing, and a green suite would not say so.
- **Disposition:** undecided. It is settled by breaking the production line on purpose, watching the test fail, and restoring it.

## D219 asserts the frame-ancestors header outside a loaded page

- **Not covered:** no browser test asserts the security header's effect inside a page the browser has loaded.
- **Evidence:** `tests/web/test_response_headers.py` checks the header on responses; no test embeds the console from another origin.
- **Declared:** 0.471.0 (2026-10-28)
- **Clause:** "D219 ships no browser test asserting the header VALUE inside a loaded page"
- **Would matter when:** an operator frames the console from another host and sees it blank, or a change relaxes the header and no test notices.
- **Disposition:** undecided. Testing it needs a second origin in the browser harness.

## Most namespace doubles in the tests are unchecked

- **Not covered:** a `SimpleNamespace` test double is checked against the real class only when its name marks it as one of five classes, or when its keywords fit exactly one dataclass under `engine/` or `endpoints/`. Any other drifts unseen.
- **Evidence:** `IMPERSONATED` and `SCOPE` in `tests/support/double_survey.py`.
- **Declared:** 0.448.0 (2026-10-24)
- **Clause:** "detection is by NAME, so ~126 of ~208 namespace doubles are unchecked"
- **Would matter when:** a stand-in of an uncovered class drifts from the real one. The suite then proves the double correct and says nothing about the code.
- **Disposition:** undecided. Each further class needs its own spec, so the decision is which classes earn one.

## Two curly-quote marker mappings are untested

- **Not covered:** the U+201C and U+201D mappings in `rsched/engine/models/refusal.py` change no outcome and have no test.
- **Evidence:** no refusal marker contains a double quote, so the mapping is never reached.
- **Declared:** 0.445.1 (2026-10-23)
- **Clause:** "no marker contains a double quote, so the two U+201C/U+201D mappings change no outcome today"
- **Would matter when:** somebody adds a marker that contains a quoted phrase. The mapping exists for that case, and then needs a test.
- **Disposition:** accepted as insurance that costs two table rows.

## An open question does not say when its routine next runs

- **Not covered:** the Decisions page says who reads an answer, and when, only once the question is answered. An unanswered one does not show that its own routine fires within the hour.
- **Evidence:** `rsched/readmodels/decisions/prospects.py` adds `pickup` to answered rows only.
- **Declared:** 0.445.0 (2026-10-23)
- **Clause:** "the client cannot see FUTURE SCHEDULES"
- **Would matter when:** the operator sorts the page by urgency, and a question whose routine runs in an hour sits beside one that waits indefinitely.
- **Disposition:** undecided. The next fire time is already known to the read model; whether an open card needs it is the judgement.

## A declined blocking ask is settled by matching a head word

- **Not covered:** a declined blocking approval is recognised by the first word of the reply, not by a structured value.
- **Evidence:** `held_not_settled` and its two word lists in `rsched/engine/asks/replies.py`.
- **Declared:** 0.444.0 (2026-10-23)
- **Clause:** "matching the phrase's head word, not by the value"
- **Would matter when:** the decline vocabulary is reworded. A test pins the head word, so that fails the gate rather than passing silently.
- **Disposition:** undecided.

## The offline replay cannot answer a gate that read the world as it stood

- **Not covered:** seven assist predicates (`uncheckpointed-repo-write`, `unclosed-delivered-report`, `notes-outgrew-memory`, `outcome-questioned`, `thin-child-brief`, `children-killed-at-end`, `work-cut-by-daemon-exit`) and the `state` and `script` exit checks are reported `not replayed` or `unknown` by `rsched gate-replay`.
- **Evidence:** each reads something the archive does not hold as it stood; `NOT_REPLAYED` in `rsched/readmodels/gatereplay_assists.py` says what.
- **Declared:** 0.701.0 (2026-12-09)
- **Clause:** "seven of thirteen assist predicates, and `state` and `script` exit checks, read"
- **Would matter when:** a harness change touches one of them. Its regression run is then the live fleet.
- **Disposition:** undecided. Making them replayable means a run records their inputs as it goes, which is a decision about what a run writes.

## `rsched gate-replay` is a command, not a self-audit stage

- **Not covered:** nothing replays the gates on a schedule. A harness change is replayed only when someone runs the command.
- **Evidence:** the command in `rsched/cli/` is the only caller of `rsched/readmodels/gatereplay.py`.
- **Declared:** 0.701.0 (2026-12-09)
- **Clause:** "`rsched gate-replay` is a command, not a self-audit stage"
- **Would matter when:** a change to a reminder pattern, an exit check or an assist predicate ships without anyone replaying it.
- **Disposition:** undecided. Self-audit's recipe is its own; adding such a stage is the operator's call.

## The provenance hold is counted, never promoted

- **Not covered:** the first outbound action after outside content is held once and counted (`provenance/outbound` in `state/assists.json`). Nothing turns the hold into an access request.
- **Evidence:** `rsched/engine/reminders/provenance.py` holds and tallies, and does nothing else.
- **Declared:** 0.701.0 (2026-12-09)
- **Clause:** "the provenance hold is counted but never promoted to an access request"
- **Would matter when:** the labels on that key show sends that went out and should not have. A hold that only informs is then too weak.
- **Disposition:** undecided. It was to be promoted only if the counts justify it.

## The `decide` models have no person-labelled eval set

- **Not covered:** `rsched judge-evals` measures the claim judge only. The decision models' answers are compared with a chat model's at the refusal screen alone, and never with a person's.
- **Evidence:** `rsched/engine/models/screening.py` records the refusal screen's answer beside the chat model's.
- **Declared:** 0.701.0 (2026-12-09)
- **Clause:** "the `decide` models have no person-labelled eval set of their own"
- **Would matter when:** a decision model is switched, or the threshold at which it clears a refusal is moved.
- **Disposition:** undecided. It needs a set of cases a person can label, which the recorded comparisons could supply.

## Recipe changes cannot be judged while rules are revised daily

- **Not covered:** `evaluable` (`rsched/measures/changes/effects.py`) keeps an editor from editing a recipe again before its last edit was measured. Nothing keeps the whole behaviour key still long enough: a library rule revision opens a new window for every routine that holds the rule, so few changes reach `MIN_RUNS` on both sides.
- **Evidence:** the *recipes judged* series on the Changes page (`rsched/measures/changes/timeline.py`).
- **Declared:** 0.702.0 (2026-12-09)
- **Clause:** "recipe changes still cannot be judged while library rules are revised daily"
- **Would matter when:** that share is read as a measure of how well recipe editing works.
- **Disposition:** undecided. How often rules and recipes are revised is the operator's to set. The alternative is to judge a change on the recipe commit alone, which would also credit it with what a rule revision did.

## A single-step rule replay cannot hold an ok decision even with the unchanged text

- **Not covered:** `rsched rule-replay` cannot tell a rule revision's effect from its own noise. Deciding an archived turn again changes the decision whichever text is in force, so neither arm reads the revision.
- **Evidence:** measured on one revision: every held-in decision also changed under the text the run had actually read, and no held-out decision was preserved.
- **Declared:** 0.702.0 (2026-12-09)
- **Clause:** "a single-step rule replay cannot yet tell a revision's effect from its own noise"
- **Would matter when:** a replay is offered as evidence for approving a rule. It would argue for whatever the reader already believed.
- **Disposition:** undecided, with four questions for the operator: whether a library util should wrap the command; who chooses the held-in points; whether a point should be decided several times and read as a rate; and whether the result accompanies `rule_confirm` automatically. The comparison (`canon.canon`) under-reports change: a rewrite of the summary alone reads as unchanged.

---

The entries below are closed. They stay because their CHANGELOG clause names no other disposition.

## The machine's console log has no size cap

- **Not covered:** the guest's serial console goes to `machine/vm/serial.log` on the host, and nothing limits the file. A clean boot starts it anew, which happens at the first use after `machine_fresh_boot_h`.
- **Evidence:** `Hypervisor.boot` in `deploy/machine/broker/hypervisor.py` passes the hypervisor a plain file, and `log_tail` reads it whole. Found by the security review of the release.
- **Declared:** 2.0.0 (2026-12-28)
- **Clause:** "the log of the machine's own console, `machine/vm/serial.log`, has no size cap"
- **Would matter when:** something in the guest gets to be root there, or its kernel writes without end: the file can then fill the disk of the host. An ordinary user of the machine can add only the kernel's few lines for each program it ends for lack of memory.
- **Disposition:** nothing is being done. The cap would be the broker reading the console through a pipe and keeping its tail.

## Closed: the fast stage and a live run did not both fit the memory ceiling

- **Not covered:** a release gate's fast stage and a live routine run could not both be guaranteed inside one memory ceiling, so the gate was refused rather than run smaller.
- **Evidence:** `fast_workers` in `tests/support/browsersource.py` now sizes the worker count to the headroom there is.
- **Declared:** 0.535.1 (2026-11-13)
- **Clause:** "the fast stage's 3,584 MB and a live routine run cannot both be guaranteed"
- **Would matter when:** the headroom is below what two workers need. The gate then waits and refuses.
- **Disposition:** closed in 0.542.0, by the operator's decision D291.

## Closed: thirteen recommended fields were judged only on the accept route

- **Not covered:** thirteen fields of a settings proposal were validated when it was accepted, not when it was filed.
- **Evidence:** `tests/settings/test_filing_validation.py` holds that no field the accept judges goes unjudged at filing.
- **Declared:** 0.455.0 (2026-10-25)
- **Clause:** "are still judged only on the accept route"
- **Would matter when:** a field is added to the accept without its check at filing. That test fails.
- **Disposition:** closed by D335.

## Closed: `rsched postdeploy` had never run against a live instance

- **Not covered:** the command's one real HTTP read, of `/api/status`, was exercised nowhere.
- **Evidence:** `tests/daemon/test_postdeploy_probe.py` exercises it against real sockets, and the daemon runs the checklist against its own instance at every boot (`rsched/daemon/watches/boot_checklist.py`).
- **Declared:** 0.445.0 (2026-10-23)
- **Clause:** "the real HTTP call to `/api/status` is exercised nowhere"
- **Would matter when:** never again in this form.
- **Disposition:** closed in 0.563.0.

## Closed: the credential watch covered one provider of three

- **Not covered:** the watch for expiring model credentials read only the endpoints behind one proxy.
- **Evidence:** the watch no longer exists. An endpoint is a transport, and a dead credential shows as the runs that fail on it.
- **Declared:** 0.445.0 (2026-10-23)
- **Clause:** "it watches only CLIProxy-bound endpoints"
- **Would matter when:** somebody proposes a credential watch again. One that covers some providers looks as if it covered all.
- **Disposition:** closed in 0.606.0, which removed the watch at the operator's choice.

## Closed: the failover findings were never measured against the live fleet

- **Not covered:** nobody had counted how many routines have a model chain that cannot fail over, because a run cannot read the server config.
- **Evidence:** `fleet_chain_problems` in `rsched/daemon/postdeploy_probe.py` checks every routine of the live instance, as the checklist's `model-chain-depth`.
- **Declared:** 0.444.0 (2026-10-23)
- **Clause:** "a run cannot read the server config (Errno 13), so an in-run count of affected routines is vacuous"
- **Would matter when:** never again in this form.
- **Disposition:** closed in 0.534.4.

## Closed: the memo of refused replies was per-process

- **Not covered:** a run's memory of what it was already refused (`rsched/engine/actions/rejectionmemo.py`) was held in memory, so a resumed leg started without it.
- **Evidence:** `rejectionmemo.rebuild` reads the schema `error` events of the leg's guard scope, and `tests/engine/actions/test_schema_memo.py` resumes a run and gets the repeat answer.
- **Declared:** 0.455.0 (2026-10-25)
- **Clause:** "the memo is per-process, so a resumed leg starts empty"
- **Would matter when:** never again in this form.
- **Disposition:** closed in 2.26.0.
