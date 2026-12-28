# Messages — the four folders of a routine

A message is text that waits for a routine's run. Each routine page shows its messages in four folders. They are a
view over files that exist anyway (`readmodels/messages.py`), not a store of their own.

| folder | source | what it holds | what you can do |
|---|---|---|---|
| **inbox** | `inbox/msg-*.json` | what waits for this routine's next run | write, edit, withdraw |
| **outbox** | the report ledger | reports this routine addressed to another, not yet read there | retract |
| **read** | `runs/<ts>/consumed/msg-*.json` | what its runs consumed, the newest 50 | nothing |
| **received** | the report ledger | its reports that the recipient has consumed | nothing |

The **Messages** page of the console (`#/messages`) is something else: the maintenance index of findings and reports
across the instance ([items](items.md)).

An answer to a question is not a message. It waits in the same directory as `answer-<qid>.json` and belongs to the
Decisions page. A report that a later one superseded stays in its folder and says which report took it over.

## One writer, one stem

Two shapes live in an inbox, and each has one writer. `tests/policy/test_policy_inbox_writer.py` fails on a third.

| file | writer | what it guarantees |
|---|---|---|
| `msg-*.json` | `inbox.file_message` | `via` names a known channel, and the filename is unique unless the caller gives a key |
| `answer-<qid>.json` | `answerfile.write` | the record is one a reader will consume; anything else is refused |

**`via` is the delivery policy.** It decides when a message is consumed and whether it counts as a person speaking. The
set is closed (`VIAS` in `messages/channels.py`), and an unknown value is refused, so no message is filed under a policy
nobody chose.

| `via` | who writes it | read by a live run |
|---|---|---|
| empty | the message box of a routine's page | no |
| `conversation` | the composer of a conversation | yes |
| `web` | a message to a run from its page, a reply that leaves a blocking question open, a decision on a report | yes |
| `web-converse` | the run page's converse box, which reopens a run that ended, and an approved recipe revision | yes |
| `web-audit` | feedback on a finding | no |
| `report` | another routine's report, or the operator's bug report | no |
| `trigger` | an event that fired the routine | no |
| `pending` | the outcome of a proposal or of an owed obligation | no |
| `background` | a detached task's result, or the daemon's recovery note | yes |
| `branch` | a branch handing back | yes |
| `schedule_once` | a one-time schedule firing | yes |
| `oversight` | a directive from the escalation ladder | yes |
| `hook` | another run of the same run tree | child runs only |

Some channels name the file by a key, for example `msg-rep-<id>` for a report and `msg-bg-<task>` for a background result.
The key makes a repeated delivery replace the waiting file, and lets a sender find its own delivery to retract it.

**Readers select `msg-*.json`.** A reader that took everything except answers would also pick up the temporary file of a
write in progress, and that message would be lost.

An answer can be **held** for the operator. No run reads a held answer until the hold is lifted.

## What a live leg is TOLD versus HANDED

- **A fresh run** consumes the whole inbox when it starts.
- **A run that is already going, or one resumed**, consumes only the channels marked *yes* above: the person talking to
  this run, and results of work this run started. The rest is addressed to the routine's next fresh run.
- **A child run** consumes only `hook` messages. The other channels belong to the root run.

What a run may not consume is named to it: the file, its channel and its first line, once per file
(`engine/loop/freightnote.py`). Otherwise the run would take an answered question for an open one and ask again.

A run reads its inbox between two steps, so one held inside a long step reads nothing, and an abort leaves the
message where it is, for the next run. The run page lists what a person sent and no run has read yet
(`GET /api/runs/{run_id}/unread`), above its message box.

Consuming a message moves its file into the run's `consumed/` directory, so it is delivered once and stays on record.

## The write surface

**Inbox.** What the next run is told is your decision until a run consumes it, so you can edit or withdraw any waiting
message, including those the engine or another routine filed. An edit rewrites the same file: the message keeps its
place and its time, and gains `edited`. The edit and a run's reading take the same lock
(`inbox.rewrite_message`), so an edit can never bring back a consumed message. Once it is consumed, both answer 404.

**Attachments.** A message takes at most 16 files of 25 MiB each. They are saved in the routine's `attachments/`, where
its file actions can read them. A file without words is a message too. Images and PDFs are shown to the model with the
message, when the model and its endpoint take them.

**Outbox.** A report is the run's own statement, so you can retract it but not rewrite it. Retracting removes the waiting
file from the recipient's inbox and appends a `retracted` event to the ledger. It is refused for a report that was
already consumed or retracted, or that had no recipient. To correct a report, write your own message to the recipient.

**Read and received** are history and have no write.

After a retraction, the report leaves the outbox and reads `dropped` on the Messages page. If it answered another report,
that one is open again ([items](items.md)).

## The page surfaces

- **The routine page, Activity tab.** The message box is at the top, with *Queue for next run* and *Run now*. *Run now*
  takes the words in the box as the brief: the run does that one job, of at most 300 characters, instead of its recipe's
  *Done when*. Picked files are filed first, so the run sees them in its first turn. The folders are further down, under
  *Messages*.
- **A transcript row's bug button.** It opens an editable report with the row's address, words and result filled in, and
  posts it to `/api/routines/{slug}/bug-reports`. That files a report from `operator` to the routine that owns the run.
  It is a report because a bug needs an id and an answer. A conversation's transcript has no such button.
- **The Messages page** lists what waits for `self-audit` in full. Comments on findings and answers to its decisions are
  edited there through the audit feedback API, because their text is composed from fields.

## API summary

| route | what it does |
|---|---|
| `GET /api/routines/{slug}/messages` | the four folders |
| `POST /api/routines/{slug}/messages` | queue a message, as multipart `text` and `files` |
| `PUT /api/routines/{slug}/messages/{msg_id}` | rewrite a waiting message's text |
| `DELETE /api/routines/{slug}/messages/{msg_id}` | withdraw a waiting message |
| `POST /api/routines/{slug}/bug-reports` | file a report to this routine as the operator |
| `DELETE /api/routines/{slug}/outbox/{report_id}` | retract a report nobody has consumed |
| `GET /api/routines/{slug}/attachment?path=…` | one attached file |

A message id is the filename without its extension. Every write takes the operator's token. The page routes are tested
in `tests/web/routines/test_messages.py`, and what a run drains in `tests/messages/test_inbox.py` and
`tests/messages/test_channels.py`.
