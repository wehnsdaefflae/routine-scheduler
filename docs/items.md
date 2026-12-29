# Items — the maintenance-item model behind the Messages page

An **item** is one unit of maintenance work on the scheduler itself. The **Messages** page
(`#/messages`) lists every item with its status, its purpose, where it came from, how old it is and
when it was addressed. There are three kinds, and the page lists a fourth row type beside them:

| type | id | what it is |
|---|---|---|
| finding | `F<n>` | something self-audit found wrong or worth improving |
| decision | `D<n>` | something self-audit needs a person to decide |
| report | `R<n>` | something a run filed with the `report` action, addressed to the routine that owns the problem or left for triage |
| summary | the run id | a routine's latest finish message |

The page opens on the summaries, which answer "what did everything I run last tell me". The
maintenance backlog is one filter away.

An item is not a [message](messages.md). A message is text that waits for a routine's run; an item is
the maintenance record a message may carry or answer.

Items are a **read model**. Several files are merged into one shape when the page asks, and nothing on
that path writes an item:

| module | what it builds |
|---|---|
| `rsched/readmodels/items/index.py` | the merged index of findings, decisions and reports |
| `rsched/readmodels/items/rows.py` | the row and the status of a finding or decision |
| `rsched/items/reports.py` | the row and the status of a report |
| `rsched/readmodels/items/summaries.py` | the summaries |
| `rsched/readmodels/items/facets.py` | owner, purpose, filters and counts |

A finding's status is **read** from what self-audit wrote. A report's status is **derived** from the
events the engine recorded for it.

## Sources

The **hook stream**, `<routines>/.control/hooks.jsonl`, is the one source of findings, decisions and
reports. `reports.jsonl` and `item-records.json` are projections of it, kept for readers outside the
engine; the page opens neither.

| file | written by | contributes |
|---|---|---|
| `<routines>/.control/hooks.jsonl` | the engine, for reports; the daemon, for findings and decisions | every report and how far it got, and every version of a finding or decision the daemon saw |
| `<routines>/.control/reports.jsonl` | the engine, from the stream | the same reports, one row or event per line |
| `<routines>/.control/item-records.json` | the daemon (`rsched/items/records.py`), from the stream | the last recorded row of every finding and decision, and when it left the report |
| `<self-audit>/audit/report.json` | the self-audit routine | its current findings and decisions; the daemon copies each change onto the stream |
| `<self-audit>/audit/changelog.jsonl` | the self-audit routine | which commit addressed which item, and when. `commit` is empty for work finished without a release |
| `<self-audit>/audit/decisions-answered.json` | the web layer (`rsched/messages/audit_feedback.py`) | a lasting marker that the user answered a decision |
| `runs/<ts>/result.md` | the engine, at a run's finish | a summary's text |

No page read opens `report.json`. The daemon (`daemon/watches/item_records.py`) reads it when it changes,
because self-audit rewrites the file whole and a read could meet half of it.

A related log is not a source of items. `<routines>/.control/config-changes.jsonl`
(`rsched/config/changelog.py`) holds one row for each change of a routine's `routine.yaml` through the
web layer: the fields before and after, the authority and the door it came in by. It is written after
the config has landed and can never refuse a write, so it is a lower bound: what it lists happened.
"Nothing recorded this change" is therefore a different answer from "the operator made it".

### No row can vanish

`report.json` holds only the items its last run considered. The item records keep the newest version
of every row it ever held, and the index builds an item from that record for each id the current
report omits. The item keeps its last recorded status and text, and `left_report` says when it left.

So a row that self-audit drops while it is `open` or `in_progress` stays in the index and in every
count. Only a recorded status ends it, or a changelog row that addressed it after it left. The daemon
files the departure as `item_dropped_live`, which appears among the blocked work and names the ids.

An item known only from the changelog or an answered marker is **archive-only**, and says so.

## The item shape

```json
{
  "id": "F202",
  "type": "finding",
  "status": "addressed",
  "purpose": "issue",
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

| field | meaning |
|---|---|
| `id` | the prefix is the type, and the namespaces never collide. A summary's id is its run id, `<slug>:<ts>` |
| `type` | `summary`, `finding`, `decision` or `report` |
| `status` | see [Status vocabulary](#status-vocabulary) |
| `purpose` | `issue` for a row that raises something, `exchange` for a report that answers, settles or closes another, empty for a summary |
| `title`, `detail` | the item's own text, unchanged. An archive-only item has neither, and the page shows its newest changelog entry instead, labelled as such. A summary's title is the routine's name |
| `origin` | where it entered: `routine`, `run_id`, `ts`, `commit`. For a finding or decision that is the audit report it was last recorded from, so `origin.ts` is **not** its age |
| `first_seen` | when this instance first saw the item, from `<routines>/.control/item-first-seen.json` |
| `first_seen_or_earlier` | true when `first_seen` is only a floor, because the item is older than that file. The page then says "or earlier" |
| `addressed[]` | every changelog row linked to this item, newest first, with its full text |
| `evidence[]` | a finding's evidence list, else empty |
| `refs[]` | other item ids named in this item's text |
| `archive_only` | true when no source holds the item's own record |

Some types carry more:

| type | extra fields |
|---|---|
| finding, decision | `owner`: who must act next, a routine's slug or `operator`, as self-audit wrote it, or empty. `left_report`: when the current report first omitted it, or empty |
| finding | `severity` |
| decision | `options[]`, `resolution` |
| report | `to`, `delivered{ts,run_id}`, `retracted`, `answers`, `settles[]`, `closes`, `answered_by`, `superseded{ts,by,to}`, `supersedes[]` |
| summary | `outcome`, `run_state`, `deliverables`, `updated` |
| any item that came back | `recurred`: the change contract's reading, see below |

- A report's owner is its `to`, or triage when it has none. `facets.owner_of` is the one reader of both
  forms. An item whose row names no owner counts as `unassigned`; the owner is never guessed.
- `to` is empty on an unaddressed report. On a report another one took over it is the carrier's target.
- `answers` is the one exchange a reply belongs to. `settles` lists every row it finishes.

## Status vocabulary

`open` · `in_progress` · `addressed` · `settled` · `dropped` · `recurred` · `unknown`

`unknown` is the absence of a recorded status. A status is never recovered by reading the title or the
detail, and a value outside the vocabulary reads as `unknown`: the read model translates no synonyms.

### Findings and decisions

The first rule that applies wins:

1. **The current report's own `status`.** The changelog is an archive and never overrides it.
2. **An answered marker on a decision with no recorded status** → `settled`. When the report still says
   `open`, the status stays `open` and the card adds an "answered" badge. A newer report that raises
   the decision again is the authority on it being open.
3. **The item left the report, and a record exists** → the recorded status. A live item becomes
   `addressed` when a changelog row linked to it is newer than its departure, and an item with no
   recorded status when any changelog row names it.
4. **Archive-only** → `settled` for a decision with an answered marker, else `addressed` when a
   changelog row names it.
5. Otherwise → `unknown`.

### An item that came back

**`recurred` is applied after these rules, and only to an item that is `addressed` or `settled`.** It
needs a measurement: a change contract (`rsched/measures/changes/contract_record.py`) that names the item, and whose
targeted signal either got worse after the change or, for a friction or health signal, was still
present with no improvement (`rsched/readmodels/items/recurrence.py`).

`addressed` says the fix shipped. The contract, written by the fix's own proposer before the evidence
existed, says whether it held. A contract without enough runs, or a signal that occurred on neither
side, changes nothing. The card says what came back, after which change, on which routine. A
`recurred` item counts as live work.

### Summaries

A summary is `open` while unread and `settled` once dismissed; the card says "unread" and "read". No
other status applies, because nobody works on a summary. Sharing the vocabulary lets one status filter
serve the whole page.

The read marker is a **watermark**: `<routines>/.control/summary-read.json` holds the newest run seen
for each routine. A newer run therefore shows up again by itself. That is also why there is one summary
per routine.

### Reports

A report's status comes from its own ledger. The first rule that applies wins:

| status | when |
|---|---|
| `dropped` | the sender or the user retracted it before the target read it |
| the carrier's status | another report took it over (`superseded`) |
| `settled` | it carries `closes: true`, or a later report answered or settled it |
| `addressed` | a changelog row names it |
| `in_progress` | its target has consumed the message, and the engine recorded `delivered` |
| `open` | otherwise |

This progression separates a hand-off that arrived from one that silently never did. A retracted reply
settles nothing.

**Delivery starts no run.** The target reads the report at the start of its next scheduled run. The only
trigger that wakes a routine is a `webhook` ([triggers](triggers.md)).

**A target that starts no run of its own is filed with a notice.** A routine that is enabled and
unretired reads its inbox, so the filing stands — but one with no cron, no lane, no trigger and no armed
one-shot begins no run by itself, and "its next scheduled run" names no time for it. The sender is told
so in the turn that filed it, with when the target last ran, while it can still file to triage instead.
A routine that would read nothing at all is refused, as before.

**The detail is capped in the delivered message only.** The message carries at most
`delivery.DETAIL_MAX` (4000) characters of `detail`; the ledger keeps the whole text. The cut message
names its own `R<n>` as the row that holds the rest, and the filing run is told how many characters did
not reach the reader and that nothing needs filing again. Disk is cheap and the prompt is not.

**Ending an exchange.** A reply is itself a new open report, so an exchange would never end by itself.
A reply that sets `closes: true` beside `answers` or `settles` is born settled: it asks nothing back. It
is still delivered, marked as needing no reply. A new report that names it reopens the subject as its
own item.

A `closes` with neither `answers` nor `settles` completes nothing. It is corrected in one place,
`disposal.Disposal`: the field is dropped, the notice is filed owing no reply and settling no row, and
the observation says so. Dropping it silently would leave the sender believing a thread was closed.
The corrected notice still counts as work for the target's run gate, because its sender asked for no
answer, not for no reader. A real closure does not count.

**Settling several rows.** `answers` names one report, the exchange this reply belongs to.
`settles: ["R<n>", …]` names every row the reply finishes; each reads `settled`, with this report as its
`answered_by`. That is how one reply ends several rows, and how a report that asks nothing back can be
closed. An earlier settlement wins over a later one: a row was finished when it was first declared
finished.

**Only the recipient may dispose of a row.** `answers` and `settles` work for the routine the report was
delivered to. Otherwise a row would leave the ledger on any report's word, its own sender's included,
with nobody having read it. `threads.disposable` checks this when the report is filed, and its two
refusals ask for different moves:

- A row delivered to another routine is that routine's to answer. Reply to it, or take the row over.
- A row addressed to nobody has to be routed first. Triage (`threads.TRIAGE_READER`, self-audit) is its
  recipient and may dispose of it directly.

A row that was taken over belongs to its carrier's target.
`tests/messages/test_report_disposal.py` holds that every live row has somebody who can dispose of it.
Rows disposed of before the check existed stay settled. `rsched reports --wrongly-settled [--json]`
lists them, each with the report that disposed of it and the owner it belonged to.

**Taking rows over.** `supersedes: ["R<n>", …]` beside `target` says "these rows are now this thread".
Each named row gets a `superseded` event and from then on reads whatever its carrier reads, through a
chain if the carrier is itself taken over. This is what routing a row and consolidating several rest on:
a report that merely named the original would leave it in triage, to be routed again.

- The first carrier wins, and a row belongs to exactly one thread.
- Naming a row that cannot be taken is refused per id: unknown, retracted, or already folded, with the
  live row at the end of the chain to name instead.
- `settles` and `supersedes` are opposites, and both on one id is refused. Settling declares the row
  finished. Taking it over moves the work here, where it stays live until this report settles.

**The open-thread cap.** A sender may have at most `threads.OPEN_THREAD_CAP` (3) open threads with one
owner. A fourth is refused, and the refusal names the open ids, oldest first. A reply, a settlement and a
fold are exempt, because each reduces the count and a cap on the way out would lose findings. A fold is
judged by the rows it actually took over.

**A target that reads nothing.** A report to a routine that starts no run would never be read, so filing
it is refused while the sender still has the context to redirect it. The refusal says which kind of off
it is — `disabled` is the operator's switch and may be a pause, `retired` means the routine reached its
finish line — and when the routine last ran. It also suggests who would read the report
(`rsched/runs/recipients.py`), best first: the routine that carries the target as a **job**, naming the
job ([jobs](jobs.md)); then its lane-mates; then the routines sharing a store with it; then those sharing
a tag. A routine whose `routine.yaml` cannot be parsed is let through, because a report about a broken
config is the one that gets it fixed.

**A report that carries `options`** is also a decision for the user. Filing it leaves a deferred decision
in the asking routine's `questions/pending/`, and the answer reaches both that routine and the target
(`rsched/messages/reports/answers.py`). The answer does not change the report's status, because the work it
decided still has to be done.

### Work that leaves the ledger

Four losses are invisible to every filter. `rsched/readmodels/items/lost_work.py` finds them, and the page
shows them in a banner above the list. They are read from prose, so they are shown for a person to judge
and block nothing.

| kind | what happened |
|---|---|
| `deferral` | an item handed part of its scope to another, which closed without its closure note naming what it was handed |
| `undelivered` | an addressed report has no message in its target's inbox and was never read, so no run can ever read it |
| `prose-closure` | a settled report says in its text that it closed a row, and its fields name nothing |
| `unrecorded-order` | an entry of [designs](designs.md) that no finding or decision quotes |

- A false `deferral` is cured by a closure note that names what was delivered. A changelog row counts as
  evidence only through its `items` field, because the deferring sentence itself names both ids.
- `undelivered` checks the message **file**, not the `delivered` event: a missing file means no run can
  read it. It judges the target by the same predicate as the page's `unroutable` count, so the two cannot
  disagree.
- A `prose-closure` names the owner, the only one whose `settles` can end the row.

## Joining the changelog

Each changelog row carries `items: ["F202", "R7"]`, the items it touched, or `[]` when it addresses none.
Self-audit writes the field; the read model only reads it. That is the one join the read model trusts, and
it is served as `link: "explicit"`.

For a row without the field, `F<n>` and `D<n>` are looked up in its text. Those links are served and shown
as `link: "best-effort"`. `R<n>` is never matched this way, because report ids are newer than every row
that lacks the field.

The file mixes compact and pretty-printed JSON objects, so it is parsed with a streaming decoder. A
line-by-line parser would silently drop every object that spans lines.

## The API

`GET /api/items` returns the merged index and what the page's header needs:

| key | content |
|---|---|
| `items[]` | the matching rows: summaries first, then items, each newest first |
| `total` | how many rows matched, before `limit` |
| `counts` | totals over the **unfiltered** set by `type`, `status` and `purpose`, and `active` |
| `report` | the current audit report's `run_id`, `generated`, `since`, `summary` |
| `changelog[]` | the 60 newest changelog rows, including those that name no item. Each `summary` is cut to its first line, at most 400 characters; `addressed[]` on an item has the full text |
| `last_run` | the self-audit routine's newest run |
| `queued[]` | every message waiting in self-audit's inbox |
| `answered_decisions[]` | decisions answered since the report was generated |
| `routine` | the slug of the self-audit routine |
| `exists` | false when self-audit is not set up. The summaries are served all the same, and `changelog` is absent |

`counts.active` splits the live rows (`open`, `in_progress`, `recurred`) into parts that never overlap.
They are never added up: a worklist and a feed in one figure could not fall to zero by working the
backlog.

| part | rows |
|---|---|
| `worklist` | items someone must act on now |
| `by_owner` | the worklist split by who must act next, largest first |
| `unread` | summaries not yet read |
| `folded` | rows another report took over |
| `unroutable` | reports whose target is no routine the instance holds. Only a person can redirect or retract them |
| `in_transit` | reports waiting for the next run of a target that will run |

A report to a routine that exists but starts no run stays on the worklist, where it reads as the stuck
row it is.

The filters combine:

| filter | matches |
|---|---|
| `type`, `status`, `purpose` | the field |
| `routine` | where the item came from |
| `target` | who a report is addressed to |
| `owner` | who must act next, by the same key as `by_owner` |
| `search` | text in the id, the title, the detail or a linked changelog summary |
| `folded` | true includes rows another report took over. They are hidden otherwise, except from a `search` |
| `limit` | the most rows to return, 500 by default |

The other routes:

| route | effect |
|---|---|
| `GET /api/items/orphans` | the four kinds of lost work |
| `POST /api/items/orphans/{report_id}/discard` | retract an `undelivered` report. 404 for an unknown id, 409 for a row that is not one |
| `POST /api/items/{item_id}/read` | mark a summary read, or unread with `{"read": false}`. 400 for any other item |
| `POST /api/items/read-all` | mark every shown summary read |
| `POST /api/audit/feedback`, `PUT /api/audit/feedback/{msg_id}` | write or edit a comment on a finding or an answer to a decision, as a tagged message in self-audit's inbox |

Feedback has its own route because its text is composed from fields. A free note for the next run, and
withdrawing any waiting message, go through the routine's message routes ([messages](messages.md)). A
decision is answered on the Decisions page, through the same inbox.

## Report ids

The engine gives every report the next `R<n>` as it appends it
(`rsched/messages/reports/ledger.py`), under the file lock the append takes, so two runs filing at once
cannot collide. A filing that cannot take the lock is refused and says so. The id comes back in the
action's observation, so the run can name it in its summary, and a later report uses it to answer.

The stream only grows. `delivered`, `retracted` and `superseded` are further rows, folded onto the
report's own by `ledger.read_reports`. The fold is memoized on the file's stat fingerprint, and the rows
it returns are shared and read-only.
