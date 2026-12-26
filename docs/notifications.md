# Notifications — how the system reaches you

**No engine or daemon path reaches a person by itself.** What needs you becomes a record on the console, and browsers
that you subscribed show it as a notification. A message through any other channel is an explicit util call by a run,
behind a permission you gave it.

## The one primitive: the record

| what an agent does | where the record is | where you see it |
|---|---|---|
| asks a question (`ask_user`) | `questions/pending/<qid>.json` | the Decisions page |
| asks for access, or for approval of a util | the same record, with another `type` | the Decisions page |
| proposes a routine, a lane change or a recipe revision | `.control/pending-creations/` | the Decisions page |
| finishes | the transcript and `result.md` | the run or the conversation |
| finishes a detached background task | a message in the owner conversation's `inbox/` | the conversation |

Answering a record on one surface settles it on all of them. Two of its fields look alike:

| field | what it answers | who sets it |
|---|---|---|
| `mode` | does the run's process wait for the answer? | the action: `blocking`, or `deferred` by default |
| `class` | could the run do its work without the answer? | the subject: `blocking` for an access request, `closing` for a plain question. `blocks_work` raises a question to blocking |

The Decisions page is ordered by `class`, so what holds work up comes first. A closing question of a finished run is
also answerable on that run's page.

## The channel: the web console, and only the web console

The console is the only place where a decision can be answered, because the waiting run reads the answer from its own
inbox. It has two notification tiers. Both are off until you enable them, per browser, in Settings → Notifications:

- **While a tab is open**, the browser shows a system notification (`static/data/notify.js`).
- **Web Push** reaches a subscribed browser with the console closed (`daemon/push.py`).

Both read the lists that the Decisions page reads: open questions and standing proposals. Each entry notifies once. A
push is withdrawn from your device when its entry is settled elsewhere.

**A messenger, a mail or a push through `ntfy` is a util call by the run.** It is visible in the transcript and needs a
permission: a `messaging-*` one for a messenger, `outbound-mail` for mail, `notifications` for your own devices. None
of them is held by default. A reply on such a channel answers no decision.

## Where this is enforced

- **The permission.** Each of these permission documents names the util, or the sending verb of it, that it reserves,
  for example `discord:send`. The action gate refuses a reserved call that the routine does not hold, and also a call
  to a util that would reach the reserved one through its `calls:` (`permissions/utilgate.py`). Reading a messenger
  needs no messaging permission, only its credentials.
- **The absence of an implicit send.** Apart from the push, which reaches only browsers the operator subscribed, there
  is no module through which the engine or the daemon could send. A new channel is a permission and a util. If an
  implicit send is ever wanted, it needs one module that every such send goes through, never a call placed in some
  caller.

`tests/permissions/test_grants.py` covers the gate, `tests/daemon/test_push.py` and
`tests/daemon/test_push_presence.py` the push.

## Example: a blocking ask, end to end

1. A run needs a decision:

   ```json
   {"say": "Need a go/no-go.", "kind": "ask_user", "mode": "blocking",
    "question": "Ship v2 today?", "options": ["yes", "no"],
    "default": "hold the release"}
   ```

2. The record is on the Decisions page at once, and the notifications go out.
3. You choose what happens:

| you | the run | the record |
|---|---|---|
| **answer** | continues with your answer | settled |
| do nothing for `ask_timeout_min` minutes | continues on its stated default | stays open as deferred; a later answer reaches the next run |
| **defer to next run** | continues on its default now | stays open as deferred |
| **decline** | reads `decision: "declined"`, with your reason if you gave one | settled |

A deferred record can also be **snoozed**: the page hides it until a time you choose, and it stays open for the
routine. An access request is not declined this way. Its answer is allow or deny, now or forever, because that is what
the engine reads to grant or refuse the access.

## Web Push: what it needs, and what it does not

- **Subscribing needs a secure context**: HTTPS, or `localhost`. On an iPhone or iPad the console must first be added to
  the home screen.
- **Receiving does not need the console.** The server hands the push to the browser maker's push service, and the text
  is in the push itself. A phone outside your network gets it. Opening the Decisions page does need the console.
- **A sleeping device gets it later.** The push service keeps a push for up to 24 hours.

**A new push is held while you are at the console.** A console tab in the foreground reports every 30 seconds
(`POST /api/push/present`), and the daemon holds new pushes until 90 seconds after the last report. The first pass after
that sends what is still open. A withdrawal is never held, because it clears an alert already on your phone.

**Subscribing takes the operator's token.** Every push carries the text of a decision to every subscribed address, so
whoever could subscribe an address would receive them all.

**Subscriptions repair themselves.** Browsers replace a subscription without telling anyone. The service worker
registers the new one when the browser reports the change, and opening Settings → Notifications registers it again.
The server drops an address its push service calls gone.

See also: [Rules & permissions](rules-permissions.md) · [Background tasks](background-tasks.md) ·
[Messages](messages.md)
