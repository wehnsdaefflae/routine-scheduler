# Notifications — how the system reaches you

There is exactly **one way** an agent — routine, conversation, or background task — contacts
you: it files a **durable record on the web console**. Delivery channels then fan out from
that record, and *you* choose which ones are on. The agent never picks a channel implicitly.

## The one primitive: the record

| What the agent does | Where the record lives | Where you see it |
|---|---|---|
| `ask_user` (blocking or deferred) | `questions/pending/<qid>.json` | **Decisions page** |
| util-approval ask (`write_util`) | same record shape, `type: util-approval` | **Decisions page** |
| finish summary (conversation reply) | the run transcript / `result.md` | the chat / run view |
| background-task result (`detach`) | a durable message in the owner conversation's `inbox/` | the conversation |

Everything that needs *a decision from you* is always on the **Decisions page** — blocking
asks, deferred asks, and util approvals share one record shape (`{mode, class, type, default,
expires}`). Answering on any surface resolves the record everywhere.

Two of those fields are easy to confuse, and the page is organized by the second (D212):

| Field | The question it answers | Who sets it |
|---|---|---|
| `mode` | did the asking run's **process** sit and wait for the answer? | the action (`blocking` / `deferred`) |
| `class` | could the run do **the work it was fired to do** without the answer? | its SUBJECT by default — a typed access `request` is `blocking`, a plain question `closing` — and the run may override it per question with `blocks_work: true` |

The Decisions page groups by **`class`**, so the top band is what is holding work up and the
one below it is what merely shapes the next run — not by whose process happens to be parked.
A `closing` ask of a run that has already **finished** rides that run's finish banner too, so it
is answerable where the result is read (`static/components/decisions/closing-asks.js`).

## The channel: the web console, and only the web console

- **Web** — always on, and the only delivery the system performs by itself. The Decisions
  page, the in-app notification tier (Settings → Notifications, opt-in), and browser **Web
  Push** (opt-in per browser, works with the tab closed). Both push tiers and the header badge
  key off the same two lists the Decisions page reads — the open questions
  (`decisions/catalog.open_decisions`) and the standing PROPOSALS (`open_proposals`: a queued
  creation or lane change, a met goal, library drift, a run's proposed revision to its own
  recipe — `.control/pending-creations/`) — so
  the surfaces can never disagree. Proposals were invisible to the badge and both push tiers
  until 2026-10; a proposal notifies once, keyed by its `pc-` id, and its push is retracted
  when it is decided.
- **A messenger** (Discord, Signal, Telegram, WhatsApp, Zulip, e-mail, an `ntfy` push to your
  own devices, …) is an ordinary
  **util call by the agent itself**: visible in the transcript, gated by that channel's
  `messaging-*` permission, never engine-implicit. A run sends there because its workflow
  says to reach a *person*, not because the system decided you should be pinged.

**There is no second decision surface** (0.230.0). Discord mirroring of blocking questions
was deleted after D48/F193: an answer given on the channel was observed not reaching the
waiting run, so the user believed they had answered while the run stalled. With it went the
two remaining engine-implicit sends — the OAuth-reauth ping and the background-task-finished
ping — so `messaging-discord` is now exactly what its siblings are: a grant to speak in a
channel, nothing more. Away-from-console reach is browser push, which needs no permission and
no util.

## Example: a blocking ask, end to end

1. A routine reaches a decision it can't make:
   ```json
   {"say": "Need a go/no-go.", "kind": "ask_user", "mode": "blocking",
    "question": "Ship v2 today?", "options": ["yes", "no"],
    "default": "hold the release"}
   ```
2. The engine files the record; the Decisions page shows it immediately and the badge +
   push fire.
3. You answer `yes` there. The record resolves and the run continues with your answer.
4. If you don't answer within `ask_timeout_min`, the run continues on the stated
   `default` and the record stays open as *deferred* — a late answer still reaches the
   next run.
5. Or you **defer it yourself** (the Decisions page's *defer to next run* button): the
   run unblocks immediately on its stated default — the timeout path, chosen by you.
   Deferred (non-blocking) records can also be **snoozed** from the Decisions page: hidden
   there until a timestamp, still open to the routine.
6. Or you say **no**: the *decline* button (`POST /api/questions/{qid}/decline`) is the
   page's first-class refusal. The item leaves the open set as **declined** — not as prose —
   and the routine that asked reads `decision: "declined"` as a value, with your reason if you
   typed one in the answer box (`rsched/messages/decline.py`, `web/questions/answering.py`). Declining
   is NOT snoozing (which leaves the question open to the routine) and NOT deferring (which
   releases a parked run without deciding): it settles the item, so a declined proposal should
   not come back unchanged. An **access request** is the one record it does not take: its "no"
   is the typed decision *deny now* / *deny forever*, which is what the engine reads to deny
   the grant.

## Web Push: what it needs, and what it does not

Subscribing is the only step that needs the console reachable. Once a browser is
subscribed, the server pushes to that browser's push service (Google's for Chrome,
Mozilla's for Firefox) over the public internet, and `static/sw.js` makes **no network
call at all** — the routine name and question text ride in the payload. So a phone off
your LAN, off your VPN, on mobile data still gets the notification; only *tapping* it,
which opens the Decisions page, needs to reach the console again.

Sends carry a **24h TTL**, so a push service holds the decision for a device that is
asleep or out of coverage rather than dropping it. (The library default is `ttl=0` —
deliver now to a connected device or discard — which loses precisely the notifications an
away operator needs, and reports success while doing it.)

**A push holds back while he is AT the console** (D280). Tier 2 exists for an operator who is
AWAY; while he is here the ask is already on his Decisions page and on the header badge, so
pushing his phone for it is the noise that trains a person to ignore the channel. The console
beats `POST /api/push/present` every 30 s — **foreground tabs only**, because a browser left
open on another desktop is not a person looking at the page — and the sender holds a NEW push
for `push.PRESENCE_S` (90 s, three missed beats) after the last beat. Held, never dropped: the
ask stays out of the dedupe set, so the first pass after his presence lapses pushes it exactly
once, and if he answered it at the console meanwhile nothing is pushed at all. A WITHDRAWAL is
never held — it clears an alert already on his phone, and leaving that there after he answered
is the same defect from the other side. Presence is its own POST rather than a flag on the
`/api/status` poll every reader makes, because a GET anyone can make must not record that a
PERSON is present.

Two further consequences worth knowing:

- **Subscribing takes the operator's primary token.** `POST /api/push/subscribe` is
  sealed like every other mutation (see the two tiers below). That is deliberate and must
  stay: `send_to_all` fans every decision's text to every stored endpoint, so a caller who
  could register a subscription would have every future decision delivered to a URL of its
  choosing — an exfiltration channel around the grant model with no transcript entry.
- **Subscriptions rotate, and a browser does not tell you.** When one is retired, the
  server only learns on the next push (404/410) — that notification is already lost. The
  service worker re-registers on `pushsubscriptionchange`, authenticating with a token the
  console leaves in a Cache entry (a worker cannot read localStorage); Settings →
  Notifications re-POSTs the live subscription on open as the fallback for browsers that
  never fire the event. Both paths are upserts keyed on the endpoint, so they are no-ops
  when nothing drifted.

A browser holding the **routine** token renders most of the console — nearly every tab is a
read — and fails on the first mutation, or on the first read the tier refuses (the settings
surface, a routine's secret names, search). That 403 carries `WWW-Authenticate: Bearer
error="insufficient_scope"`, on which `static/data/api.js` drops the token and re-opens the
gate; ordinary 403s (a protected template, the credentials dir, a denied path) omit the
marker and are left alone.

## For developers: no implicit outbound send exists

No engine or daemon path reaches a person by itself. Both reach the user by writing the
durable record and nothing else; `daemon/push.py` renders that record to subscribed
browsers — that is the whole away-from-console tier. There is no notification seam module,
because there is nothing for one to carry.

A message to a person is therefore an explicit util call by the RUN, gated by a
`messaging-*` permission; a new channel is a permission plus a util. If an
engine-implicit channel is ever wanted, it arrives the same way plus ONE seam module every
implicit send goes through — never as an inline util call sprinkled into a caller. What
must not arrive without it is the failure D48 recorded: a channel that looks like it can
answer a decision, and silently cannot.

See also: [Rules & permissions](rules-permissions.md) · [Background tasks](background-tasks.md)
