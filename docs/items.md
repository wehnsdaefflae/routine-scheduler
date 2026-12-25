# Items — the maintenance-item model behind the Messages page

D74 (operator order 2026-08-05) landed in full: every text is for or from an individual
routine, each routine page carries the four message folders (docs/messages.md — the folder
model, the write surface and the retraction decision live there), and the page this model
feeds is named **Messages** (`#/messages`). The ITEM vocabulary below — ids, statuses,
`GET /api/items` — is unchanged by the rename: an item is not a message, it is the
maintenance record a message may carry or answer.

An **item** is one unit of maintenance work on the scheduler itself: a self-audit
**finding** (`F<n>`), a self-audit **decision** (`D<n>`), or a **report** (`R<n>`) filed by
any run through the ungated `report` action — addressed to the routine that owns the problem,
or left unaddressed for triage. The Messages page (`#/messages`) is the one place where every
item is listed with its status, what it is for, where it came from, how old it is and when it
was addressed. It replaced the old Log and Audit pages in 0.106.0 (as Items, renamed in D74).

A fourth type joined them in 0.294.0 (operator order 2026-09-05): a **summary** — a routine's
latest finish message, the one text a run writes for a person to read. It had a page of its own
that nothing else linked to, next door to the page that already indexed everything the instance
has to say, so the page was deleted and the summary became an item type. It is the page's
DEFAULT filter: landing on Messages now answers "what did everything I run last tell me", and
the maintenance backlog is one chip away. That reverses D75's "a worklist first, an archive on
request" — deliberately, because the backlog is a producer's view and the summaries are the
reader's.

Items are a READ MODEL: five files on disk are merged into one shape on demand
(`rsched/readmodels/items/index.py` for the four maintenance sources, `rsched/items/reports.py`
for an `R<n>`'s own shape and derived status, `rsched/readmodels/items/summaries.py` for the fifth).
The report half sits apart because it answers a different question: a finding's status is READ
from what self-audit wrote, a report's is DERIVED from the event rows the engine stamped. Both
are read from ONE store, the hook stream: since F945 step 5 the findings and decisions of the
current report come from it too, so the page no longer draws its halves from a file a routine
rewrites whole and a stream that only appends. Nothing in this path writes an item — the
self-audit routine owns `report.json`,
the engine owns `reports.jsonl`, the web layer owns the answered-decision markers, the changelog
is written by self-audit's own runs, and a summary is `runs/<ts>/result.md`, which nothing but
the engine's own finish ever touches.

## Sources

| file | owner | contributes |
| --- | --- | --- |
| `<self-audit>/audit/report.json` | the self-audit routine — and since F945 step 5 a source NO engine read opens: the daemon observes it onto the stream below and every item surface reads it from there, with one deliberate exception (the backfill that carries the pre-stream history, `items.records.read_file_records`). Step 5 cut over the item index; the two readings that still opened the file — the deferral-orphan banner and the Decisions page's answerable cards — were cut over after it, through `items.records.read_report`, which is the CURRENT report folded from the stream in this file's own shape | findings + decisions, and their CURRENT status — as the stream carries them, verbatim |
| `<self-audit>/audit/changelog.jsonl` | the self-audit routine | the archive: which commit addressed which item, when (`commit` empty for a builder completion without a release, whose items self-audit settles) |
| `<self-audit>/audit/decisions-answered.json` | the web layer (`messages/audit_feedback.py`) | durable "the user answered this decision" markers |
| `<routines>/.control/hooks.jsonl` | the engine (`rsched/messages/reports/ledger.py`, D152) — the SOURCE, written first, and since step 9 also what every report surface READS (`rsched/messages/reports/ledger.py`) | every report a run filed, and how far an addressed one got; since F945 also every finding and decision the engine has observed (`rsched/items/records.py`), so one stream carries all of it — and the Messages page reads it WHOLE: `readmodels/hook_activity.whole_stream` folds every row by whom it concerns (`rsched/readmodels/hook_recipients.py`) and reports how many of them it attributed, so a source no reading places is visible as a gap rather than absent |
| `<routines>/.control/reports.jsonl` | the engine, as a PROJECTION of the stream above — kept for its readers OUTSIDE the engine (the operator reads it by eye, routine scripts fold it); no engine read opens it | the same reports, in the same bytes it has always had |
| `<routines>/.control/config-changes.jsonl` | the web layer, at every door that writes a routine's `routine.yaml` (`rsched/config/changelog.py`, F1020): the shared choreography `web/routines/config_write.write_routine_config`, the grant apply, and the grant-decision rows. Append-only, written AFTER the config write has landed and unable to refuse one, so it is a LOWER BOUND on what happened — a line that is there happened | one row per change: the routine, the fields, each field's before/after, the authority it ran under (every config-mutating route refuses the routine token, so a write that reached one was the operator's) and the door it came in by. `config.changelog.provenance` answers "who authorized this field", so a bleed check can say "granted by the operator on the routine page at 14:02" instead of "changed", and "nothing recorded it" is a DIFFERENT answer from drift |
| `<routines>/.control/item-records.json` | the daemon (`daemon/watches/item_records` → `rsched/items/records.py`), as a PROJECTION of the stream above — the hook is written first and this file is folded from it (F945), in the same bytes and for the same readers it has always had | the LAST RECORDED row of every finding and decision `report.json` ever carried, and when it left |

`report.json` carries only the CURRENT window (schema 1: `run_id`, `generated`,
`since{commit,window}`, `summary`, `findings[]`, `decisions[]`) — a report lists the items
that run considered, not every item that ever existed.

**No row can vanish** (2026-11-05). The item records keep the newest version of every row the
file has ever held, observed by the daemon whenever the file changes, and the index builds an
item from that record for every id the current report omits — with its last recorded STATUS
and its own prose, and `left_report` saying when it left. So a row self-audit's rewrite drops
while `open`/`in_progress` stays live in the index and in every count; it is ended only by a
recorded status, or by a changelog row that addressed it AFTER it left. The departure itself
is filed as `item_dropped_live` on the blocked-work surface, naming the ids. This exists
because the changelog did NOT keep every dropped item visible, as this page used to claim:
walking all 239 committed versions found F216, F217, F322, F355 and F445 dropped while live,
named by no changelog row, and gone from every surface. An item known only from the changelog
and the answered markers — dropped before the records began — is *archive-only* and says so.

`findings.json` / `decisions.json` there are NOT item stores despite their names: per-run
scratch from the routine's first runs (keyed by run id, arbitrary payloads), which nothing reads.

## The item shape

```json
{
  "id": "F202",
  "type": "finding",
  "status": "addressed",
  "title": "Run messages could not carry file attachments",
  "detail": "…the item's own prose…",
  "origin":   {"routine": "self-audit", "run_id": "self-audit:20260725-000002",
               "ts": "2026-07-25T00:38:00+00:00", "commit": "5854843551"},
  "first_seen": "2026-07-22T10:00:00+00:00", "first_seen_or_earlier": true,
  "addressed": [{"ts": "…", "commit": "d0ab60d…", "run_id": "self-audit:20260725-000002",
                 "summary": "0.103.0 — F202 run messages carry file attachments…",
                 "title": "", "link": "explicit"}],
  "evidence": ["src/rsched/web/runs/messages.py"],
  "refs": ["F200"],
  "archive_only": false,
  "severity": "improvement"
}
```

- **`id`** — `F<n>` finding, `D<n>` decision, `R<n>` report. The prefix is the type, and the
  three namespaces never collide. `R` was chosen over `B` because the user's own
  reviewer-backlog items are written `B<n>` in prose and would mislink. A SUMMARY's id is the
  RUN id it came from (`<slug>:<ts>`): there is no `S<n>` namespace and no counter to own one,
  and an `S1` would read like the ids a finish's accounting carries (`d1 met: …`).
- **`type`** — `summary` | `finding` | `decision` | `report`.
- **`status`** — see below. The key is `status`, never `state`: decisions already carried
  `status` on disk and a synonym would fork the vocabulary.
- **`title`**, **`detail`** — the item's own prose, verbatim from its source. An archive-only
  item has neither (nothing on disk holds them); the UI shows its newest `addressed` entry
  instead, labelled as coming from the changelog.
- **`origin`** — where the item entered the system: `routine`, `run_id`, `ts`, `commit`.
  For findings and decisions that is the audit report that raised them; for reports the run
  that filed it; for an archive-only item the EARLIEST changelog row linked to it, the first
  trace of it rather than the moment it was raised. `origin.ts` is NOT an age — a finding's
  reads as the last wholesale rewrite of report.json.
- **`first_seen`** + **`first_seen_or_earlier`** — when this instance first saw the item, so an
  age is computable and "the ten oldest" answerable (F753). Spec and only writer:
  `rsched/items/firstseen.py` over `<routines>/.control/item-first-seen.json`. An item predating that
  store's epoch carries a FLOOR, rendered "or earlier"; a report and a summary read exactly.
- **`addressed[]`** — every changelog row linked to this item, newest first: `ts`, `commit`,
  `run_id`, `summary`, `title`, and `link`. This is the "when was it addressed" history, and it
  carries the FULL prose: a reader looking an item up wants the whole entry.
- The answer's own **`changelog`** key — the whole-archive section, newest 60 rows — carries each
  row's FIRST LINE instead (`CHANGELOG_SUMMARY_CHARS`, with `…` where prose continues). That
  section renders exactly one line per row, and shipping the rest was 85,931 of the key's 95,641
  bytes, measured 2026-10-19 (F560): every reader of this endpoint had to spill the answer to a
  file and fold it with a script first. `addressed[]` above is where the full text stayed.
- **`evidence[]`** — the finding's own evidence list (findings only, else empty).
- **`refs[]`** — other item ids (`F`/`D`/`R`) named in this item's own prose, so the graph is
  navigable. This scan includes `R` — unlike the changelog fallback below, the prose is
  current rather than historical.
- **`archive_only`** — true when no source holds the item's own record any more and it
  survives solely through the changelog / answered markers.
- **`left_report`** — on a finding or decision the current report no longer holds but the
  item records do: when the report first omitted it (`""` while it is in the report).
- **`owner`** (findings and decisions) — who must act next, verbatim from the row self-audit
  wrote: a routine slug, or `operator` for an item only the operator can move. `""` when the
  row names none, which the counts show as `unassigned` — never inferred from the status or the
  prose. A REPORT's owner is its `to`, or self-audit's triage when it has none, so it carries no
  field of its own (`facets.owner_of` is the one reader of both).
- Type extras: **`severity`** (findings), **`options[]`** + **`resolution`** (decisions),
  **`to`** + **`delivered{ts,run_id}`** + **`answers`** + **`settles[]`** + **`closes`** +
  **`answered_by`** + **`superseded{ts,by,to}`** + **`supersedes[]`**
  (reports; `to` is empty on an unaddressed one, which has no routing to show, and on a FOLDED
  one it is the carrier's target — the row does have an owner now; `closes` is true on a
  terminal acknowledgment; `answers` is the ONE exchange this reply belongs to while `settles`
  lists every row it terminally disposed of; `superseded` names the report that took this row
  over and `supersedes` the rows this one took — see the status rules below).

## Status vocabulary

A **summary** uses the same vocabulary rather than a synonym: `open` while unread, `settled` once
the operator has dismissed it. It is never `in_progress`, `addressed` or `dropped` — nobody works
on a summary, they read it. Reusing the two words is what makes the page's existing
live-status default (`open,in_progress,recurred`) land exactly on the unread ones, reproducing the old Summary
page's Unread-by-default behaviour with no new machinery; the card renders them as "unread" and
"read", because those are the right words on a card and the wrong ones in a shared vocabulary.

The read marker is a WATERMARK — `<routines>/.control/summary-read.json`, `{slug: newest run
seen}` — so a newer run resurfaces on its own and nothing has to go back and clear the old one.
That is also why exactly one summary per routine is listed: per-run rows would need a real
per-run store, and 542 of them would drown the maintenance items they share a page with.

`open` · `in_progress` · `addressed` · `settled` · `dropped` · `recurred` · `unknown`

`unknown` is not a state an item is *put* into — it is the absence of a recorded status.
The self-audit routine emits a `status` on every finding it writes, from this vocabulary
(its `write-report` stage carries the table). A finding still reading `unknown` is one written
before that landed, and that is the correct rendering for it — `report.json` is rewritten whole
every run, so the statuses converge without a backfill. Status is NEVER recovered by parsing the
title or detail prose.

Precedence, in order — the first rule that applies wins:

1. **The report's own `status` field**, when the item has a report entry carrying one and
   the value is in the vocabulary. `report.json` is always the authority on current status;
   the changelog is an archive and can never override it.
2. **A durable answered marker** (`decisions-answered.json`) on a decision with no report
   status → `settled`. The user answering a decision is a recorded fact, not an inference.
   When the report DOES still say `open`, rule 1 wins and the status stays `open` — the
   marker rides along in `answered_decisions` and the card overlays an "answered" badge,
   the same overlay the Decisions page uses. A newer report re-raising the decision is the
   authority on it being open again.
3. **Dropped from the report, with a record** → the RECORDED status, except `addressed` when
   a changelog row linked to it is newer than its departure (`readmodels/items/rows.recorded_item`).
4. **Archive-only with at least one linked changelog row** → `addressed`. The item has
   dropped out of the current report and a recorded code change names it.
5. Otherwise → `unknown`.

**`recurred` is applied AFTER the five rules, to a CLOSED item only** (`addressed` or `settled`),
and only on a measurement: a change contract naming the item in its `items`
(`rsched/changecontracts.py`, D262) whose targeted signature read, after the change, either
REGRESSED or — a friction or health signature — still present with no movement
(`readmodels/items/recurrence.py`). The report's `addressed` said the fix shipped; the contract,
written by the fix's own proposer before the evidence, says whether it held. A contract still
`underexposed`, and a signature that never occurred on either side, change nothing. The card says
what came back, after which change, on which routine. A `recurred` item counts as live work
(`facets.OUTSTANDING`) and is in the page's default filter.

A status value outside the vocabulary is a data error and reads as `unknown`; the read model
does not translate synonyms.

### Reports

A report carrying **`options`** is two things at once (F621): work routed to its target, and a
DECISION for the user. The filing leaves the ordinary deferred decision record in the asking
routine's own `questions/pending/`, typed `report` and carrying `report` (the `R<n>`) plus
`report_target` — so the question reaches every surface the user reads, his answer lands in the
asking routine's inbox for its next run, and the target is told what he decided through an
inbox message keyed `msg-decision-<R id>`. The row's own status is unaffected by the answer: a
report is settled by a REPLY (`answers` / `settles`), never by a decision card.

An `R<n>` derives its status from its OWN ledger, which is the authority for it the way
`report.json` is for an `F<n>`. In precedence order: **`dropped`** when the user RETRACTED
it before the target consumed it (`ledger.retract_report`, docs/messages.md — the
recipient never saw it, so no other state can apply, and a retracted reply settles
nothing); **the CARRIER's status** when the row was SUPERSEDED (see below); **`settled`** when
the row itself carries
`closes: true` (see below) or when a later report DISPOSED of it — `answers: "<this id>"`, the
one-to-one reply, or `settles: [… "<this id>" …]`, the many-rows terminal claim — the target
replied, having acted or having said why not; **`addressed`** when a changelog row names the
id; **`in_progress`** once an ADDRESSED report's target drained the message from its inbox and
the engine stamped a `delivered` event onto the row; otherwise **`open`**.

That progression is the whole reason the ledger exists: it distinguishes a hand-off that
carried from one that silently never arrived. An addressed report's card shows that routing;
an unaddressed one has no routing and simply waits in triage. Delivery never starts a run; a
target that
wants to be WOKEN by deliveries declares a `report` trigger on its own Triggers card
(docs/triggers.md) — bursts coalesce into one run per cooldown window.

**Where the detail cap bites.** A report's `detail` is capped at `delivery.DETAIL_MAX` (4000
characters) **in the DELIVERED message only**: the ledger row keeps it whole, and the cut
message carries a marker naming its own `R<n>` as the row holding the rest (`delivery.clip_detail`,
implemented in `rsched/messages/reports/delivery.py` — the bound belongs to the DELIVERY, not to the ledger;
D177, the operator 2026-10-11: *"the ledger is cheap disk, the prompt is the scarce resource, and
R2436's lost question would have been recoverable"*).
The filer is told in its own observation how many characters did not reach the reader, and that
NOTHING needs re-filing — the delivered marker already points the reader at the row (it once
offered "re-file it as a short follow-up", and runs paid a turn and a second row for a fix the
engine had already applied; the marker also named an `rsched items` command that never existed)
(F660 — before that, the cut was silent and a truncated report
read exactly like a complete one: 273 rows of the live ledger end mid-word at exactly 4000
characters, and R2436's cut-off tail WAS the question it was asking, which left that exchange
unclosable). Those 273 rows stay as they are — the text is gone from before this change and a
re-cut would only make it look recoverable.

**The terminal acknowledgment.** A reply row may set `closes: true` beside `answers` (a bare
`closes` is ACCEPTED and CORRECTED in one place — `disposal.Disposal`, so the action layer and
an out-of-band caller cannot disagree: the field is dropped, the notice is filed owing no reply
and settling no row, and the filing observation says exactly that. D196, the operator
2026-10-18, first had it refused loudly at both entrances; what he rejected then — and what the
correction is still built to avoid — was dropping `closes` SILENTLY, which accepted the filing
while its sender believed a thread was closed that was not, so the drop is now always
reported. `supersedes` is NOT one of those faces: folding rows makes this report their thread,
which is the opposite of ending it. A corrected notice is still delivered as freight the run
gate admits, marked "no reply needed — settles no row": the sender asked for no answer, not for
no reader, and marking it a closure would have hidden it): a real closure settles its target as
any answer does AND is itself
born settled — it asks nothing back, so the exchange ENDS there instead of ratcheting (every
answer otherwise being a new open report waiting for one more reply). A closure is still
delivered when addressed, with the message marked "no reply needed"; answering a closure
anyway is harmless — it is already settled — and only a NEW report that names the closure
reopens the discussion, as its own open item.

**The many-rows settlement.** `answers` is a SCALAR — the one exchange a reply belongs to — and
for a while that was the only way a row could be settled. Two shapes could not be expressed, and
both were measured on this ledger as F497 (D134, operator-selected 2026-09-18):

- **A reply that genuinely finishes several rows could settle only one.** R1585 answered R1308
  *and* R1328 in its own title, carried `answers: "R1527"`, and left both at 11 and 12 days with
  an empty `answered_by` — a day after they had been genuinely answered.
- **A report that asks nothing back could not be settled at all.** A fold-carrier, or a plain
  FYI, answers no single row, so `closes` had nothing to attach to and the row was born `open`
  forever (today `settles` carries that claim, and a bare `closes` is corrected, not lost). Seven
  such carriers sat open on 2026-09-16, four of them saying "no reply needed" in their own prose.
  Because folding empties triage while minting one open carrier per fold, `live` could not fall
  below the number of folds — which is why a flat `live` beside `triage: 0` puzzled three runs.

So a reply may declare **`settles: ["R<n>", …]`**: every row named reads `settled`, with this
report as its `answered_by`. `answers` keeps its one job (which exchange this reply belongs to)
and `settles` carries the terminal claim, so `closes` is now valid beside EITHER — a report that
settles rows needs no `answers` to be born settled. An earlier settlement wins over a later one:
a row was finished when it was first declared finished. Settling is exempt from the open-thread
cap for the same reason a reply and a fold are — it reduces the count.

`settles` and `supersedes` are opposites and the validator refuses both on one id: **folding
moves the work here** (the row joins this thread and stays live until this one settles), while
**settling declares it finished** (the row ends now, and this report holds nothing).

**A disposal belongs to the row's RECIPIENT** (D182, operator-answered 2026-10-15). `answers`
and `settles` dispose of a row only for the routine the row was DELIVERED to — which is what the
schema always said (`answers` is "the id of a report you RECEIVED") and what nothing enforced:
the action layer validated the GRAMMAR of `answers`/`settles`/`supersedes` thoroughly and the
relationship not at all, so a row left the ledger whenever ANY report named it, its own sender's
included. Measured over the 2,110-row ledger before the fix: **492 disposals were made by
someone who was not the row's owner, 317 of them of rows never routed to anyone** — those went
with nobody having read them. The operator's own bug report R2552 disappeared from every open
view 14 seconds after he filed it, settled by its own follow-up.

The gate is a WRITE precondition in the report handler (`threads.disposable`), with two
refusals that stay apart because they need different moves: a row delivered elsewhere is its
owner's to answer — reply to the owner, or `supersedes` it to take the thread over — while an
**unrouted row must be routed before anyone but triage can settle it**. An unaddressed row's
recipient is triage (`threads.TRIAGE_READER`, self-audit), so triage may dispose of it
directly (F840, 2026-11-05): before that an unaddressed row about triage's OWN subject had no
disposer at all — settling was refused as unrouted, routing was refused because a routine
cannot address itself — and R3173 sat in triage with its defect fixed.
`tests/messages/test_report_disposal.py::test_every_live_row_shape_has_someone_who_can_dispose_of_it`
holds the invariant that every live row shape has a disposer. A FOLDED row's owner is its carrier's target, followed to the end of the chain,
so the ordinary route-then-reply pass is unaffected. The READ model is deliberately untouched:
the rows already disposed of this way stay settled, because re-deriving them would hand triage
hundreds of rows at once.

**Which rows were they?** "Do not re-open them" and "nobody can ever see which ones they were"
are two different decisions, and only the first was taken — for a year the only artefact that
knew the number was a docstring comment. `rsched reports --wrongly-settled` is the question
(`threads.disposed_by_non_owner`, R3246): every row a non-owner disposed of, with id,
sender, date, title, the report that disposed of it and the owner it belonged to — `""` for
exactly the ones that were never routed, which is how they went with nobody having read them.
The listing is built from `disposable` itself, one call per disposer, so it can never disagree
with the refusal a run would get today: triage disposing of an unaddressed row is its owner's
act (F840) and is not listed, the FIRST disposal decides as it does everywhere else, and a
retracted reply disposed of nothing. The ledger is append-only, so no data was lost — the
capability to ask was. It is a READ: no row re-opens and no verdict changes.

**What it answers today, measured on the live ledger (2026-11-07), and why the number is not
492.** Over 2,768 folded rows the verb lists **236 rows, 69 of them never routed** — while the
raw predicate D182 quoted still gives **495 non-owner disposal claims, 319 of them unrouted**,
which is that measurement reproduced. The difference is not a change of mind about which rows
were wronged; it is two rules decided since. **246** of those claims are `self-audit` disposing
of an UNROUTED row — and `self-audit` *is* `TRIAGE_READER`, so **F840 made exactly that its
owner's act**: an unaddressed row's recipient is triage. Another **22** are later reports
re-naming an id whose first disposal already settled it. 495 − 246 − 22 = 236. So the listing
answers "which rows would today's gate have refused", not "which claims did the old gate let
through" — the second is a historical fact about a gate that no longer exists, the first is what
a person can act on. `R2552`, the operator's own report disposed of by its sender 14 seconds
after he filed it, is in the 236 with `owner: ""`.

**The fold: one thread, one owner.** A report may declare `supersedes: ["R<n>", …]` beside its
`target` — "these rows are now this thread". Each named row gets a `superseded` event
(`{ts, by, to}`), and from then on reads whatever the carrier reads: `settled` when the carrier
settles, `dropped` when it is retracted. Its `to` becomes the CARRIER's target — a folded row
that still read "no target" would be re-routed by the very triage query the fold exists to
satisfy, which is F492 again one level down. How it got there is not lost: `superseded` names
the carrier, and the card renders `folded into R<n> → <owner>` in place of the sender→target
line. The fold is a CHAIN — a carrier can
itself be taken over later — and `items.reports.resolved_carriers` follows it to the
live thread, so a row never reads the status of an intermediate nobody is working. First fold
wins: a row belongs to exactly one thread, and a second carrier cannot steal one another is
already answering for. A `supersedes` naming such a row is REFUSED, and the refusal answers per
id (R3364): unknown to the ledger, retracted, or `is folded into R<n> — the live row; name that
instead`, the carrier at the END of the chain. One shared reason named none of the three, and
this is the one precondition a caller cannot see coming — a row anyone has already folded is no
longer takeable, and nothing says so until it files — so the refusal naming the live row is what
makes the retry cost no second turn (`routine-improver:20261111-020001` turn 128 spent one).

It exists because two documented operations had no mechanism (F492/D110, 0.345.0):

- **Routing.** Handing a triage row to its owner produced a new report that merely NAMED the
  original. The original kept its empty `target`, so the next triage pass found it untriaged
  and routed it again — R1491/R1496/R1516/R1517/R1519/R1520 were each routed twice inside two
  days (R1525, then R1558). Routing that leaves the original behind is duplication.
- **Consolidating.** The `problem-routing` rule has said "add your evidence to the OLDEST open
  one rather than opening another" since 2026-08-31 and named an append the append-only ledger
  could not perform. Live reports went from 28 to 50 in the eleven days after that shipped.

**The open-thread cap.** `file_report` refuses a report that would open more than
`threads.OPEN_THREAD_CAP` (3) parallel threads from one sender to one owner, and the
observation names the open ids oldest-first. A reply (`answers`) and a fold (`supersedes`) are
exempt — both REDUCE the thread count, and capping the way out is how a cap loses a finding.
A fold is judged by what the ledger actually takes over under its lock, not by what it asked
for: rows another filing folded first leave it a plain new thread, and the cap applies.
That pairing is the whole design: the cap is only fair because the fold exists.

**A target that would never READ it.** A targeted report is delivered into
`<routines_home>/<target>/inbox` and read on that routine's next SCHEDULED run — so a routine that
starts no run accepts rows forever and reads none. 24 such reports were found open, the oldest six
weeks (F614). `report` now refuses at FILING, which is the only moment a sender still has the
context to redirect it, and the refusal names **which kind of off** and **the last run date**:
`enabled: false` is the operator's switch and may be a pause (one of those 24 targets had run two
days before the count, so `disabled` is not `defunct`), while `retired` is the routine's own finish
line reached and is permanent. Nothing is written and nothing is dropped — the row comes back as an
observation, and the sender re-files it to the owner that holds the problem now, or leaves `target`
out so it goes to triage, which is read. Which owner that is was the sender's guess until the
refusal started SUGGESTING it (`rsched/runs/recipients.py`): the usual reason a routine is switched
off is that its work moved, so the refusal names the routines that would read the report, best
first — the one carrying the target as a task (docs/jobs.md, "Merging routines"; the task is
named, so the hand-off lands on the right work), then its lane-mates, the routines sharing a store
with it and the ones sharing a tag. Every suggestion is a routine that reads; the sender is never
offered itself. An UNKNOWN target's list of valid slugs is likewise only routines that read. A routine whose `routine.yaml` cannot be PARSED also reads
as disabled in the registry, and is deliberately let through: a report about a config that no longer
parses is exactly the report that gets it fixed.

**Deferrals whose carrier closed without delivering them.** An item routinely defers part of its
scope into another ("the sidebar panel ships with F324's shared component"). The carrier then
ships its OWN scope and closes, the changelog `items` join records the carrier as addressed, and
nothing checks that what was deferred INTO it actually shipped — the deferral existed only as
prose. The deferred piece becomes an open item nowhere and is simply gone. That is not
hypothetical: D98's stopping-conditions panel was deferred into F324 on 2026-08-21, F324 closed
`addressed` on 2026-08-26 naming R339/R340/R341/F336 as delivered, and the panel was never built.
`readmodels/items/lost_work.py` reads the ledger for deferral phrasings naming a carrier and flags any
whose carrier is CLOSED and whose closure evidence — the carrier's own `detail` plus the
changelog rows whose `items` name it — never mentions the deferring ids. (Prose mentions are
deliberately not evidence: the deferring sentence names both the source and the carrier, so
counting them would make every deferral its own proof of delivery.)

**An addressed report whose message was never written.** The same module carries the second loss
mechanism, because it is lost the same way — off every filter, counted in every backlog figure,
and owned by nobody. `file_report` writes the ledger row and the target's `inbox/msg-rep-<id>.json`
in ONE call (through `messages/inbox.file_message`, the one writer of that shape — the
`rep-<id>` stem is an idempotency key, which is exactly why the delivery can be read back by
name and retracted), so an addressed report always has a message waiting for its target's
next run. A row
appended any other way — an operator batch written straight to the stream — has a `target` and no
message, so the target can never drain it, never stamp it `delivered`, and it reads `open`
forever. Twelve rows from the 2026-08-29 web-UI migration are exactly that (D114). The check is
the FILE, not the stamp: a stamp says a run has read the message, while the file's absence says no
run ever can. Retracted rows are excluded — retraction unlinks the message on purpose — and a
message still sitting in the inbox is the normal waiting state, not this.

**A live row a SETTLED report's prose claimed to dispose of.** The third loss mechanism
(in the same module, F793), and the one where the row looks attended to: some report
said in its own words that it closed the row, while its `answers`/`settles`/`supersedes` named
none of it. R2886 is the specimen — it opened "Closing R2313. Both halves disposed of", carried
`answers: "R2743"` + `closes: true` + no `settles`, and R2313 stayed the oldest live row on the
instance for 20 days. F770 ships the predicate (`claims.undisposed_claims`) and says so
on the FILING observation, which warns and deliberately does not refuse — so the claim used to be
evaluated once, in front of the one party who already believed the row was closed, and never
again: a run that does not act on its own observation stranded the row exactly as before. This is
that predicate's second reader. It flags only a claim whose claimant is itself SETTLED (while the
claiming thread is open the pair is being worked and the filing warning is still in front of the
author who can add the field) and never a retracted one, it reads liveness with the ledger's own
`threads.still_owed` rather than a second opinion, and it names the `owner` — the routine
the row was delivered to, the only one whose `settles` can end it. The flag quotes the words that
claimed, taken from the text that was judged: the title, else the detail's opening sentence.

`GET /api/items/orphans` serves these, tagged `kind: "deferral"` / `kind: "undelivered"` /
`kind: "prose-closure"`, beside the docs/designs.md orders no row quotes
(`kind: "unrecorded-order"`), and the Messages page banners them above the list, one group per kind
(`static/views/messages/orphan-banner.js`), because they are invisible to every filter below it. It
SURFACES rather than gates — a human judges the promise, and the fix for a false-positive
deferral is to write the closure note so it names what it delivered. Each group filters by its
OWN kind: a group written as "not the other one" put every new kind into the deferral group,
where it threw on a field deferrals have and it does not.

Both the banner and this page's `unroutable` count answer one question — can anything ever drain
this row? — so since F768 they answer it with ONE predicate: the fleet as `registry.scan` keys it
(`web/fleet/api_items._fleet`), handed to `lost_work.undelivered` as `installed` and
reported per row as `target_installed`. The banner used to probe `<home>/<target>/routine.yaml` by hand instead, which
keys the fleet by DIRECTORY NAME while `scan` keys it by the slug inside each file: wherever those
differ — a reported problem rather than a refusal — the banner could call a row deliverable while
the count beside it called the same row stranded. Two surfaces disagreeing about whether work is
drainable is the shape of the defect F738 was built to end.

The stream is append-only. The report row is written by the `report` action; the `delivered`,
`retracted` and `superseded` events are further rows, folded onto it by `ledger.read_reports`
— ONCE per append, behind the read-models' stat fingerprint. The fold is not cheap and it
grows with the fleet's traffic (2.9 MB / 2,199 lines today), and it answers every routine
page's Messages panel, every orphans read and every outbox retraction; re-parsing it per
request made the page slower in proportion to how much the fleet talks. The rows it hands
back are shared and read-only — every consumer folds them into new dicts.

A closure (`closes: true`) is delivered like any other addressed report but never WAKES its
target: the receiving routine's `report` trigger skips a closure-only inbox, so an
acknowledgment costs the recipient nothing and is read by the next run it holds anyway
(docs/triggers.md § Firing semantics).

## Joining the changelog

Each changelog row carries an explicit `items: ["F202", "R7"]` field naming the items it
touched — that is the only join the read model trusts (`link: "explicit"`), and self-audit's
`act-apply-fixes` stage requires it on every row it appends (`[]` when a commit genuinely
addresses no item; never omitted). Rows written before that field existed are matched by
scanning their `title`/`summary`/`detail` prose for
`F<n>`/`D<n>` tokens, and those links are flagged `link: "best-effort"` in the API and shown
as best-effort in the UI. The prose fallback never matches `R<n>`: bug ids postdate every
historical row, so any `R` in old prose is a false positive.

The `items:` field is written by the self-audit routine, which is the changelog's author.
The read model consumes it and never authors it.

The changelog file mixes pretty-printed and compact JSON objects, so it is parsed with a
streaming `json.JSONDecoder().raw_decode` loop rather than line by line. A line-oriented
parser silently drops every multi-line row.

## The API

`GET /api/items` returns the merged index plus the header the page needs:

```
items[]              the matching items, newest origin first (`total` = matches before `limit`),
                     each with its `first_seen` age stamp. A FOLDED row is left out unless
                     `folded=1` or a `search` names it (see the filter below, and a `?focus=`
                     reflink turns it on): counting one would put this page 14 apart from
                     self-audit's own vitals line over the same ledger.
counts{type,status,  totals across the UNFILTERED set, for the filter chips
       active}       (`readmodels/items/facets.py`). `active` cross-tabulates the other two
                     into five parts that never overlap: `worklist` (non-summary, non-folded
                     items open or in_progress, minus those in transit) + `unread`
                     (summaries still open) + `folded` (rows another report took over) +
                     `unroutable` (addressed reports whose target is no routine the home
                     holds any more) + `in_transit` (addressed reports still `open`, aimed at
                     a routine that will run — its next scheduled run drains them, and nobody
                     can act on them before; one aimed at a routine that EXISTS but starts no
                     run — switched off, retired — stays on the worklist, where it reads as
                     stuck). UNROUTABLE is the one no owner can ever clear: a routine that was
                     deleted or ARCHIVED leaves nothing `registry.scan` can see (it skips
                     `.archive/`), hence no inbox and no run, so the row is drainable by
                     nobody, and on the worklist it read as live work waiting on an owner who
                     is gone (F738 — R2629, `steward-hub-maintainer` → `grants-radar`, archived
                     2026-10-19). It is counted and named apart, never dropped: the row is
                     work somebody filed, and only a person can re-route or retract it. The
                     two fleet facts are the CALLER's (`api_items._fleet`, off one
                     `registry.scan`) — `readers` the routines that will run, `installed`
                     every routine the home holds whatever its state; `facets` reads no
                     disk, and without either set nothing is judged by it. The headline is the
                     one place summing them LIES: a worklist and a feed in one figure can
                     never fall to zero by working the backlog, so a steady backlog reads as
                     a growing one (2026-09-15: "53 open" was 37 items and 16 unread).
                     Neither `type` nor `status` can answer it alone — neither is
                     conditioned on the other, and the type totals are lifetime.
                     `by_owner` splits the worklist by WHO MUST ACT NEXT (see `owner`
                     above), largest first: on 2026-10-18 it read 100 with one item the
                     operator could move, and nothing said so.
report{…}            the current report's meta: run_id, generated, since{commit,window}, summary
changelog[]          the 60 newest changelog rows, including ones that name no item
last_run{…}          the self-audit routine's most recent run
queued[]             EVERY message waiting in the routine's inbox (editable/withdrawable);
                     tagged reviewer feedback carries its structured fields (kind/target/…)
answered_decisions[] decision ids answered at-or-after the report's `generated`
exists               false when the self-audit routine is not set up yet
```

The report's `findings`/`decisions` arrays are NOT echoed — they ARE the items. The whole
changelog rides along because an item's own history sits on its card, and a row naming no
item would otherwise be unreachable.

Filters (all optional, combinable): `type`, `status`, `routine` (matches `origin.routine`),
`target` (who a report was addressed TO — the other end of `routine`, and what a routine
reconciling its own inbox asks with), `owner` (who must act next — the same key `by_owner`
counts, so a chip and its filter agree; a summary has none), `search` (substring over id, title, detail, and the
addressed summaries), `folded` (include rows another report has TAKEN OVER; hidden from
browsing by default because a folded row cannot be answered and settles with its carrier,
never hidden from a `search` that names one), `limit`.

The STRUCTURED reviewer feedback (finding comments, decision answers) keeps its tagged
channel: `POST`/`PUT /api/audit/feedback` (`rsched/web/fleet/api_audit.py`) write and edit tagged
messages in the self-audit routine's inbox, where the next run drains them — their text is
re-formatted from fields, which is why they cannot ride the generic endpoint. Everything
else — the free note for the next run, and withdrawing ANY queued message — goes through
the generic per-routine message endpoints (docs/messages.md, D74). Answering a *decision*
still happens on the Decisions page, through the same inbox.

## Report ids

The `report` action stamps a monotonic `R<n>` on every report as it is appended
(`rsched/messages/reports/ledger.py`), under the same advisory file lock the append takes, so two runs filing
at once cannot collide; a filing that cannot take the lock (a holder stalled past the lock's
timeout) is refused and says so, rather than numbered without it. The id comes back in the
action's observation, so the filing run can name it in its own summary, and it is how a later
report CLOSES this one (`answers`). Every
row in `reports.jsonl` carries an `id`; there is no id-less form to handle.
