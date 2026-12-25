# Schedule-once — one-shot time trigger

> **Status: IMPLEMENTED in 0.71.0** (audit decision **D27 → A**, scope (a): any
> `scheduling`-holder may target any routine, itself included). This document is
> both the design rationale and the shipped design. Code: `src/rsched/scheduling/schedule_once.py`
> (spool), `src/rsched/daemon/managers/schedule_once.py` (`OneShotManager`), the `schedule_run` action
> (`engine/actions/actions.py` + `engine/actions/admin_handlers.py`), the `scheduling` permission
> (`library-seed/permissions/scheduling.md`), the API (`web/routines/api_schedule.py`), the routine
> page's *Schedule once* card (`static/components/schedule-once.js`) and the week strip's
> one-shot points, with `tests/test_schedule_once.py` and `tests/ui/test_schedule_once.py`.
> Where the shipped code departs from the original spec below, the text says what shipped.
> Cross-refs: `docs/triggers.md` (event triggers), `src/rsched/config/schedule.py` (cron),
> `src/rsched/permissions/capabilities.py` (capabilities), `src/rsched/daemon/managers/triggers.py` (the fire manager
> this mirrors).

## Motivation

Today a routine fires on **cron** (repeats forever) or **manually** (now) or on an
**event trigger** (webhook). There is no way to say *"run once at a specific future
instant, then never again."* Use cases:

- A run schedules its own follow-up: *"re-check the BahnBonus seat in 3 days."*
- A user arms a single future run from the routine page without inventing a throw-away
  cron they must remember to delete.
- One routine arms a **one-shot on another routine** (with permission) after some
  milestone — the reviewer's explicit ask: *settable / activatable / deactivatable by
  another routine.*

## Where it lives — a daemon-owned `.control/` spool, NOT `routine.yaml`

The sharp constraint (from `permissions/capabilities.py`): **`routine.yaml` is NEVER writable by a run** —
config is the user's. Event triggers (`triggers:`) are `routine.yaml` config precisely
because only the user/UI creates them. A one-shot that a *routine* must be able to set
therefore **cannot** be a `routine.yaml` entry.

So model it like `restart.request` and the webhook event spool
(`.control/triggers/<slug>/`): a **daemon-owned request spool** the web layer AND a
gated engine action may write, and the daemon consumes.

```
<routines_home>/.control/schedule-once/<slug>/req-<id>.json   # one armed one-shot
<routines_home>/.control/schedule-once/<slug>/state.json      # daemon fire ledger
```

**Also on the hook stream, as a projection** (D152 gap 5, `rsched/scheduling/scheduleproj.py`): an
armed one-shot IS a `schedule`-triggered hook — the campaign's fourth trigger kind, declared at
step 1 and unused until this one — with its ending (`fired` · `cancelled` · `skipped`) written
as a later row about the same id. **The spool above stays the SOURCE**, which is the one
difference from a report (where the hook is the source and a failed write refuses the filing):
the daemon fires from the spool, consuming the request file IS the non-repeating guarantee, and
a stream that is append-only would turn "has this fired?" into a fold over later rows — strictly
worse than a file that is gone. So the hook row is best-effort and can never stop a one-shot
being armed. What it adds is the answer to *what will fire later*, which no store could give
across mechanisms; `scheduleproj.request_of_hook` is its exact inverse, so the projection is
testable rather than asserted. **That answer is now a page:** `readmodels/hook_activity.py`'s
`next_fires` folds the pending one-shots out of the stream — an arming row with no later row
about the same id carrying a terminal event — and `GET /api/hook-activity` serves them to the
Messages page's hook-activity panel, soonest first, each with its target routine, instant,
reason and who armed it. One past its instant is shown as `overdue` rather than dropped: it is a
request the daemon has not consumed yet.

The week strip's per-routine `one_shots` still come from the spool — and the two readings are
now COMPARED on every strip read (`rsched/readmodels/scheduleparity.py`). It is report-only: the
spool's own instants are what is served, the stream's fold is read beside them, and a
disagreement files `hook_stream_diverged` naming each request as `<slug>/<request id>` (the one
identity both stores share). Both directions are a shortfall with different repairs — the spool
ahead means an arming row never landed, so after the switch the strip would lose a real fire;
the stream ahead means a terminal row never landed, so the strip would draw a fire that cannot
happen. Switching the strip's read to the fold is the D152 campaign's remaining step, staged
behind a week of this check reading clean.

```jsonc
// req-<id>.json  (atomic write, mirrors triggers.write_event)
{
  "id": "so-4f9a01bc",                    // server/engine-generated stable handle
  "fire_at": "2026-07-22T03:00:00+00:00", // absolute UTC instant (aware)
  "reason": "re-check BahnBonus seat availability",
  "requested_by": "self-audit:20260719-101727",  // or "ui"
  "created": "2026-07-19T10:30:00+00:00"
}
```

This keeps `routine.yaml` the user's, makes the one-shot *operational state* the daemon
owns, and reuses an idiom the codebase already trusts (crash-safe file spool + daemon
ledger).

The idiom is a MODULE, not a shape to copy: `rsched/core/spool.py` owns writing an entry, listing
one slug's entries, listing the slugs that have any (`slugs_with`), the fire ledger
(`read_state` / `write_state`) and dropping entries that can never fire (`drop`). This module
keeps only the one-shot VOCABULARY — the family name, the `req-` prefix, fire-time parsing and
what a request means. "Mirrors `TriggerManager`" below is a statement about the shape of the
tick, not a licence to re-implement the mechanics: `slugs_with_requests`, `read_state` and
`write_state` were byte-identical to the trigger spool's until they became one.

## Firing + auto-deactivate

A new **`OneShotManager`** (`daemon/managers/schedule_once.py`) mirrors `TriggerManager`, ticked by
the `Scheduler` after the cron loop and beside `triggers.tick` (`daemon/scheduler.py`,
5 s tick). Each tick, for every `req-*.json` with `fire_at <= now`:

1. **Same fire gates as cron/trigger fires** — skip if `runner.draining` or
   `runner.is_active(slug)`. The request stays and fires on the next free tick
   (overrun-safety and coalescing for free, exactly like `TriggerManager._service`).
2. **Fire** via `runner.fire(cfg, reason="schedule_once")`, injecting `reason` as an inbox
   provenance message first (inject-then-fire, crash-safe, mirrors `TriggerManager._fire`).
3. **Auto-deactivate = consume.** On a successful fire, **delete `req-<id>.json`** and
   record the fire in `state.json` (`last_fired`, `fires++`). The armed file is gone, so
   **nothing can re-fire it** — this IS the non-repeating guarantee (no `routine.yaml`
   rewrite, no self-disabling cron).
4. A req whose routine is missing, switched off or RETIRED (its finish line reached) is dropped
   with a log line (`core/spool.drop`, as for a trigger event).

**Missed is skipped** (D237, operator 2026-11-05: *"yes, skip missed one-shots too"*). A request
nobody was there to fire is consumed UNFIRED and filed as `oneshot_skipped` (`reason`: `down` or
`paused`) on the blocked-work surface: one whose `fire_at` fell before the daemon process
started (it came due while the daemon was down), and one that comes due while scheduling is
paused. A request that is only WAITING — its routine still running, the daemon draining — is not
missed and fires as soon as it can. (Until 0.500.0 a missed one-shot fired on the first tick
however stale, on the reading that a request should eventually run once; the operator decided a
missed fire is skipped whatever kind it is.)

**When it may fire.** `fire_at` is an ISO-8601 instant (naive reads as UTC) or an offset from
now (`+3d`, `+2h`, `+30m`, `+45s`), and must lie in the future and at most a year out
(`schedule_once.MAX_HORIZON`) — anything else, an offset too large for a date included, is
refused: a 422 from the API, a `bad_fire_at` observation from the action.

## Deactivate / cancel before firing

- **Cancel** = delete the req file (idempotent). This is what the UI Cancel button and the
  routine `cancel` variant both do — by id, or every request armed on the routine when the
  action names no id. There is no paused state (the spec's `active: false` was not built).

## The cross-routine permission + engine action (the novel part)

Routines cannot write `.control/` (outside `fs_write_roots`) nor `routine.yaml`. So arming
is a **new engine action** the engine executes un-sandboxed, exactly like `write_util` /
`remove_util` / `detach`:

- **New gated action kind `schedule_run`.** Fields: `{target: <slug>, fire_at: <iso or
  relative like "+3d">, reason: <text>}`; a `cancel` variant by `{target, cancel: true, id?}`.
  Wire in `actions.py` (KINDS, REQUIRED_FIELDS, KIND_EXAMPLES, validate: `is_slug(target)`,
  `fire_at` parseable and in the future, non-empty `reason`).
- **Gating.** Add `schedule_run` to `capabilities.GATED_KINDS`, sourced from a new conduct
  permission doc `library-seed/permissions/scheduling.md` whose
  `requires.actions: [schedule_run]` drives the activation cascade; add to
  `capabilities.DEFAULT_KIND_SOURCE`.
- **Dispatch.** `engine/actions/actionroute.py` routes to `admin_handlers.handle_schedule_run`, which
  resolves the target routine dir, writes the spool req atomically engine-side, and returns
  the created `id`; an unknown target gets the valid slugs and close matches back instead of a
  bare refusal. `cancel` removes the file. A CONVERSATION may target itself — the "remind me in
  3 days" flow: its request is namespaced `conv--<slug>` in the spool, so a same-named routine
  can never be mis-fired, and the manager wakes it by RESUMING the conversation. The fire
  text is filed `via: schedule_once`, which is in `channels.LIVE_MESSAGE_VIAS` for exactly this
  reason: a resumed leg drains only that set, and a conversation never boots fresh.
- **Cross-routine scope** (a real decision for the build — flag in D27):
  - **(a)** Any routine holding `scheduling` may target ANY routine. Simple; fits the current
    single-operator deployment (every routine is the same owner). **Recommended now.**
  - **(b)** Consent model: a target opts in (`accepts_scheduled: true`) or the armer carries a
    `targets:` allow-list. The hardening path if multi-tenant ever arrives.
  - **Self-targeting** (a routine arming its own follow-up) is the common case — always allowed.

## API + UI

- **API** (web layer, sibling of `api_schedule.py` / `api_hooks.py` — the web layer already
  writes `.control/`):
  - `POST /api/routines/<slug>/schedule-once` `{fire_at, reason}` → writes a req (user/UI path).
  - `GET /api/routines/<slug>/schedule-once` → armed one-shots + fire ledger (a
    `describe_*` like `describe_triggers`).
  - `DELETE /api/routines/<slug>/schedule-once/<id>` → cancel.
- **UI** — a *Schedule once* section on the routine page, behind the *Schedule & gate* group's
  *more* beside Triggers: a local-time datetime picker (converted to an absolute UTC instant on
  write, reusing `schedule.py`'s server-tz conventions), a reason field, and the list of armed
  one-shots with a Cancel button + last-fired ledger. Arming is an action, not a setting: it
  lands at once rather than waiting for the page's accept.
- **Dashboard** — armed one-shots surface as single future points in the week strip
  (`api_schedule.schedule_week`), so the operator sees them alongside cron fires.

## Testing plan (as built: `tests/test_schedule_once.py`, `tests/ui/test_schedule_once.py`)

- **Unit:** spool read/write/consume; `OneShotManager.tick` fires when due, defers on
  active/draining, consumes on fire, drops on a routine that is missing, off or retired,
  SKIPS a req due before boot or while paused (D237), leaving a later one armed.
- **Action:** `validate_action` for `schedule_run` (bad slug, past `fire_at`, empty reason);
  grants gating (denied without `scheduling`).
- **Web + UI:** the three endpoints; a `tests/ui/` Playwright flow (arm → appears → cancel →
  gone; stub-daemon fire consumes the req). Every UI change is exercised in the gate
  (CLAUDE.md).

## Why this needs sign-off (D27, not a self-evident fix)

It adds a **new engine action kind** (`schedule_run`) — a change to the **action-schema
contract** — plus a new conduct permission and a new **cross-routine authority**. Those are
behaviour/contract changes, so they go through a decision (**D27: approve this spec &
implement**), never a unilateral audit fix. This document is the spec that decision approves.

## Alternatives considered

- **`routine.yaml` `triggers:` entry `type: once`** — rejected for the routine-set case
  (`routine.yaml` is never run-writable); it would force two homes (UI-config vs routine
  spool). The unified `.control/` spool serves both the user and a routine.
- **A cron that fires once** — cron has no "once"; it would need a self-disable that
  rewrites `routine.yaml`, fighting the user-owns-config invariant. Rejected.
