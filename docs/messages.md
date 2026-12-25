# Messages — the four folders of a routine

Every text in this system is for or from an individual routine (or both). D74 (operator
order 2026-08-05) gave that one surface: each routine's page carries four message folders,
and the maintenance index (formerly the Items page) is the **Messages** page (`#/messages`,
see docs/items.md — the item model, ids and `GET /api/items` keep the item vocabulary).

The folders are a READ MODEL over the EXISTING stores (`rsched/readmodels/messages.py` —
no new store, no new writer):

| folder | source | meaning | writes |
| --- | --- | --- | --- |
| **inbox** | `<routine>/inbox/msg-*.json` | waiting for this routine's next run | create · edit · delete |
| **outbox** | ledger rows with `target`, no `delivered` | hand-offs the recipient has not consumed | retract only |
| **read** | `runs/<ts>/consumed/msg-*.json`, newest first (capped) | consumed by this routine | none |
| **received** | ledger rows with a `delivered` stamp | hand-offs the recipient consumed | none |

A row a later report has TAKEN OVER (`supersedes` — docs/items.md) carries its `superseded`
stamp into whichever folder it is in, so a hand-off whose thread moved elsewhere says where to
read it instead of sitting there looking unanswered. It does not LEAVE the outbox: the fold
changes which thread answers for the problem, not whether the message this row already put in
the recipient's inbox is still waiting to be drained.

`answer-*` files (question answers) stay off this surface on purpose: they belong to the
Decisions page's record, and rendering them as messages would fork that vocabulary.

## One writer, one stem

The directory holds TWO record shapes and each has exactly one writer:
`msg-*.json` → `messages/inbox.file_message`, `answer-<qid>.json` → `messages/answerfile.write`
(D143). They are separate writers on purpose — the message seam validates `via` against the
closed `VIAS` set and produces freight a drain consumes, while an answer has no delivery
policy and must never buy a run (docs/triggers.md) — and `tests/test_policy_inbox_writer.py`
allow-lists exactly those two, with the invariants each holds as the stated reason. A third
direct write into an `inbox/` is a test failure naming the seam to call, so a new shape in
that directory is a design decision somebody has to write down rather than a filename
somebody spells.

The answer shape had the same history as the message one and was finished later: four
modules spelled `inbox/answer-<qid>.json` themselves at seven sites (the answer, the
answer-and-run-now rewrite and the defer marker in `web/questions/answering`, plus
the decline there, `web/questions/patch_verdicts` and `messages/questions.revise_answer`),
each stamping its own `ts`. What the seam adds beyond one spelling: a record carrying neither
`text` nor `defer` is REFUSED at the write, because both readers skip such a file without
consuming it — it would wait in the inbox unread, and an answer does not admit the run that
might have noticed; and a correction to an already-filed answer (`answerfile.update`, what the
`approve & apply` button reports through) rewrites a still-queued file and creates nothing, so
correcting an answer a run already drained cannot re-file it as fresh for the next one.

Every `msg-*.json` file is written by `messages/inbox.file_message` and by nothing else. The
channels differ only in what they pass it: a `via` (which decides WHEN the message is
consumed — see below), the extra keys that channel adds (`attachments` for a conversation
message, the run page's injection and a routine-page queued message alike, `command` for a
conversation message, `report`/`from`/`closes` for a delivered report, the audit editor's
structured feedback fields), and — for the channels whose filename is a KEY rather than a
timestamp — a deterministic `name`.

That last one is why the rule needed restating: a report delivery is `msg-rep-<id>` so the
sender can see whether its own delivery is still queued and retract it, a background
result is `msg-bg-<task>` so a re-delivery replaces the pending message instead of queuing a
second, and the user's answer to a report-born decision (F621 — a report that carried
`options`) is `msg-decision-<R id>` into the TARGET's inbox, so a revised answer rewrites that
one message rather than queuing a second about one report. Seven modules used to write the filename themselves to get that, each with its own
`ts` spelling and its own uniqueness rule, and one of them was a character-for-character copy
of the writer's own line.

Every scanner selects `msg-*.json` — the stem the one writer produces — never "every file
that is not `answer-*`". The old filter also matched `paths.atomic_write`'s in-flight
`.msg-….json.XXXX.tmp`, and each reader lost something different to it. The drain reached
that temp file on a fresh boot, could not parse it, logged "not a message file" and renamed
it into `consumed/`, so the writer's `replace()` raised and the message was lost. The report
trigger's watch (`daemon/triggers`) is documented FAIL-OPEN — anything unreadable WAKES —
so a race with any inbox write bought a whole run of the recipe. And the run gate
(then a hand-rolled check of its own) counted ANY file, so a queued question ANSWER — the one
thing that must never start a run — read as freight the gate had to admit a run for.

## What a live leg is TOLD versus HANDED

A FRESH run's boot drains the whole inbox. A leg that is not a fresh boot — a mid-run turn
boundary, or a continuation leg on a finished run — drains only `LIVE_MESSAGE_VIAS`: the user
talking to THIS run, plus the results of work this run started (a detached background task's
delivery, a branch's hand-back, a one-shot's fire text — a conversation's "remind me in 3
days" fires by RESUMING it, and a conversation never boots fresh, so off this set the
reminder was never delivered). Everything else (an audit
decision answer, a sibling's report delivery, a routine-page queued message) is addressed to
the routine's NEXT FRESH run, and a follow-up leg draining it wholesale silently ate answers
meant for that night's run (D92/D93).

A CHILD run drains one channel and one only: `hook`, a RUN-TREE message from its parent
(`engine/runtree.drain_child`, D152 step 3 / F695). Before that, `feeds.drain_injections`
returned at once for every `ctx.depth > 0`, so a child drained nothing — which is what made a
parent's spawn `prompt` its only word down and a child's finish summary its only word up. The
narrowing is the same D92/D93 rule from the other side: a child's inbox is its `sub/<n>/` dir,
the operator's channels belong to the ROOT run, and a child widened to the live set could only
ever eat freight addressed to the routine.

That exclusion stays. What such a leg now gets is a NAME for it: `inbox.queued_freight`
lists the waiting files — via, timestamp, report id, first line — and the composer renders
them as one digest section, consuming nothing. The run is told to go and read the file, never
handed its contents.

The silence was the defect. On 2026-09-21 a decision was answered at 16:01 through the
Decisions page, the run finished at 16:02, and three continuation legs later the operator
asked what that decision meant. The run explained it as still OPEN, with a recommendation —
because nothing in its context said an answer was sitting in `inbox/` that it was not allowed
to consume. "did you lose my answer again?!"

## The write surface (the D74 decision record)

**Inbox — full write access.** The inbox is the user's queue: what a routine's next run
gets told is the user's call right up until a run drains it. That covers every `msg-*`
file — user-filed, engine-filed (trigger events, schedule-once notices, background
results) and delivered reports alike, because the inbox file IS the delivery vehicle.

- `POST /api/routines/{slug}/messages` — MULTIPART `text` + `files` — queue a message, with
  optional file ATTACHMENTS, for the next run (the routine-bound home of the old "note for
  the next run", F233; attachments D275). Returns the message id, the saved `attachments`
  rels and a `delivery` hint (`mid-run` when a live run will drain it at its next turn
  boundary).

  Uploads go through the ONE saver every channel shares
  (`web/files/attachments.save_attachments`: streamed to disk, at most
  `MAX_ATTACHMENTS_PER_MESSAGE` per message and `MAX_ATTACHMENT_BYTES` each, 413 on either)
  into the ROUTINE dir's `attachments/` — the run's own working dir, so each recorded rel
  resolves for `read_file` and `view_image`. The rels ride the record under `attachments`,
  which the drain reads off any `msg-*` file to auto-attach images and PDFs, and the
  text carries the readable `[attached files]` block.

  BOTH DRAINS auto-attach (F1038). The turn-boundary drain of a live run does it in
  `engine/loop/feeds.inject_user_message`; a FRESH run's boot drain does it in
  `engine/boot.attach_first_message_media`, which puts the media on the kickoff — the same
  helper that carries a conversation's first-message attachments, and the same one converter
  (`engine/mediaops.media_from_paths`) in both. Until then only the mid-run path attached
  anything, so a run FIRED with a file saw its paths in the opening prompt but could not see
  the image itself until it spent a turn on `view_image`.

  **An attachment with no words is a message** (the D275 decision): dragging a screenshot in
  and saying nothing is the ordinary case, so `text` may be empty when files came with it and
  the attachment block becomes the body. It is never left literally empty — the drain injects
  only a record with a truthy `text` and logs anything else as "not a message file",
  consuming it without the run ever seeing the file. No words AND no file is still a 400.
- `PUT /api/routines/{slug}/messages/{msg_id}` `{text}` — rewrite the text in place: the
  SAME file, so the queue position holds; the original `ts` is kept, `edited` stamped.
  Engine keys (`report`, `from` — delivery stamping matches on them) survive; structured
  reviewer-feedback fields (`kind`/`target`/`choice`/`raw`, api_audit's) are dropped —
  they describe the text that was replaced.
- `DELETE /api/routines/{slug}/messages/{msg_id}` — withdraw; the run never sees it.
  Gone from the inbox = consumed = immutable: both mutations answer 404 then. Every in-place
  edit (this route, the conversation queue's, the audit feedback editor's) goes through
  `messages/inbox.rewrite_message`, which checks and writes under the drain's own lock
  (`inbox/.lock`): an `atomic_write` re-CREATES a missing path, so a drain landing between a
  separate check and the write re-queued the consumed message and the run received the edit
  twice. `tests/test_policy_inbox_writer.py` fails on a write to a `queued_message` path.

**Outbox — retraction, nothing else.** Outbox rows are derived from the append-only report
ledger (`.control/reports.jsonl`, docs/items.md), and a report is the RUN's utterance: the
user neither authors one (user→routine text is an inbox message on the target) nor rewrites
one (that would put words in the run's mouth and fork the ledger's record). The one write:

- `DELETE /api/routines/{slug}/outbox/{report_id}` — retract a not-yet-consumed addressed
  report (`ledger.retract_report`). The pending `msg-rep-*.json` is unlinked from the
  target's inbox (the recipient never sees it) and a `retracted` event row is appended
  under the ledger lock; the report row itself is never touched. A correction is a NEW
  message the user writes into the target's inbox, in their own voice.

Retraction refuses a consumed delivery (a `delivered` stamp, or the file already drained),
an unaddressed report (nothing is pending anywhere), and a second retraction. A target
whose inbox no longer exists can never consume the message, so its absence does not block
the retraction there.

**Read and received are history.** No write endpoint exists for either — a consumed
message belongs to the transcript record.

## Lifecycle effects of a retraction

- The row leaves the **outbox** (it is neither waiting nor consumed; it never enters
  `received`).
- On the Messages page the item reads **`dropped`** — retraction outranks every other
  report status (docs/items.md § Reports).
- A retracted reply (`answers: "R<n>"`) settles NOTHING: the answer never arrived, so its
  target reverts to its own delivery state.
- The target's `report` trigger cannot fire on it any more (the inbox file is gone), and
  `read_reports` folds the event as `retracted: {ts}` for every consumer.

## The page surfaces

- **Routine page → Messages** (`static/views/routine/messages.js`): the four folders as
  tabs with counts, each message a row whose edit / withdraw / retract show on hover or focus;
  the inbox composer is the ONE message box at the head of the Activity tab — "Queue for next
  run" files it in the inbox, "Run now" starts a run that does the box's one line as its brief
  instead of the recipe's Done when — with its ATTACHMENT picker
  (D275 — the same `components/files/file-picker.js` the chat composer uses: chips, and
  paste-to-attach so a copied screenshot becomes a file), per-message edit / withdraw, outbox
  retract (confirm dialog), run links on read/received rows. Live-refreshed on the routine's
  own run lifecycle events (a run drains the inbox at boot).

  **Run now files the picked files first** (F1038). `POST /routines/{slug}/run` carries the
  brief and nothing else, so the page uploads whatever the picker holds through the multipart
  messages endpoint BEFORE it fires — awaited, so the files are on disk in time for the new
  run's boot drain. The run therefore opens with their paths in its MESSAGES section (the
  `[attached files]` block the endpoint appends to the message text) and with the
  natively-viewable ones already attached to its kickoff
  (`engine/boot.attach_first_message_media`), so its FIRST action can act on the file. Left
  for the inbox instead, a file arrived only when a LIVE run reached its next turn boundary —
  turns after a time-critical run needed it.

  An attached file is shown BACK on the queued message and on its consumed `read` row —
  images as thumbnails, anything else as an open chip (`components/files/attachments.js`,
  shared with the chat's user bubbles). The bytes come through
  `GET /api/routines/{slug}/attachment` with the auth header and render from a blob URL,
  because an `<img src>` cannot carry it; a new tab goes through `components/files/blob-tab.js`, the
  console's one rule for that (a blob URL carries this origin, so a type that can hold script
  opens inside a sandboxed frame). The panel owns those object URLs and revokes them on every
  re-render and in its `destroy()` — a thumbnail holds its decoded image until then.
- **Run page → a transcript row's 🐞** (F217, `components/transcript/row-tools.js`): the second way a
  message reaches an inbox. Every transcript row carries ⧉ copy and 🐞 report-as-bug; the 🐞
  opens a PRE-FILLED, editable message — the row's address (run, sub-run, turn, kind), the
  narration, the brief and the result — and queues it to the routine that owns the run through
  the same generic `POST /api/routines/{slug}/messages` as the composer above, so it lands in
  that routine's inbox, editable and withdrawable until a run drains it. It files a MESSAGE and
  not a report, deliberately: a report is a RUN's utterance (above), and there is no
  report-filing route in `web/` — this added none. A transcript mounted without a routine (a
  conversation's work fold) shows no 🐞, there being no inbox to address.
- **Messages page** (`static/views/messages/page.js`, docs/items.md): the maintenance index,
  plus self-audit's whole inbox queue ("waiting for the next run" — every queued message,
  editable and withdrawable until a run consumes it) and the note composer. The note is a
  PLAIN user message through the generic POST above (D74 phase 4) — no `[AUDIT note]` tag;
  only the structured feedback kinds (finding comments, decision answers) keep the tagged
  `api_audit` channel, because their text is re-formatted from fields.

  A queued message's ATTACHMENTS are shown back here too (D275 — the operator's scope answer
  named "the Messages page", and this is the page that lists the whole queue): the row carries
  the rels (`audit_feedback.queued_messages`) and renders through
  `views/messages/queued-attachments.js`, which owns the object URLs. Its own module because
  `views/messages/page.js` is over the size bar and frozen at its ratchet ceiling — and because the
  LIFETIME is the real work: this page reloads its whole queue on every submit, edit,
  withdrawal and filter change, so each pass revokes the one before it (`newPass`) and the
  view's teardown revokes the rest.

## API summary

```
GET    /api/routines/{slug}/messages              the four folders (rsched/web/routines/messages.py)
POST   /api/routines/{slug}/messages              create an inbox message — MULTIPART
                                                  (text + files), attachments included
PUT    /api/routines/{slug}/messages/{msg_id}     edit a queued inbox message (text only)
DELETE /api/routines/{slug}/messages/{msg_id}     withdraw a queued inbox message
DELETE /api/routines/{slug}/outbox/{report_id}    retract an undelivered addressed report
GET    /api/routines/{slug}/attachment?path=      serve one attached file back, attachments/
                                                  only (rsched/web/routines/files.py)
```

All writes take the operator's primary token (mutating routes are primary-only by default,
R94). Message ids are the inbox filename stem (`msg-…`); the id pattern keeps `answer-*`
files and path tricks out of reach.

A routine's inbox is also not readable through the API by a RUN: the read-only routine token
is refused on `/api/fs`, `/api/settings` and `/api/debug` (R94 — "read-only" is not "may read
anything"; a util subprocess is handed that token inside a Landlock jail). A run reads what
it may read with `read_file`.
