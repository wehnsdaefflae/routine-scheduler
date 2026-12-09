# Consequence reminders — a caution that fires at the action, not at the boot

A **reminder** is `(trigger → consequence)`: a pattern, the KIND saying what that pattern is tested
against, and the short caution the match is worth interrupting for. At the default kind — `action`,
the canonical one-line rendering of an action — a matching action is HELD before it executes: it
does not run, the model is shown the caution, and it decides again.

A routine writes reminders for ITSELF, and may also set one on ANOTHER routine (`remind.target`):
the hook then fires in that routine's runs, and that routine — not the one that set it — decides
on each fire whether it stays.

A reminder is ONE CONFIGURATION OF A HOOK (D152). A hook is five fields — trigger, addressee,
payload, delivery, disposition — and a report, a consequence reminder and a mid-run injection
are three settings of them: a reminder's trigger is `match` (over an action, a result, the
turn's own prose, or a turn moment), its addressee is this routine's own future runs or
another routine, and its delivery is `hold_before_action` at the `action` kind and
`turn_boundary` at every other. That is also why only the `action` kind can hold: holding is
the one delivery moment that can change what runs. Every write is recorded in the one hook
store, `.control/hooks.jsonl` (`rsched/hooks`, docs/architecture.md) — and so is the target's
DISPOSITION of a foreign hook (`keep` · `mute` · `remove`), as a later row about the same id,
which is what keeps "when was this muted, and by whose run" answerable after a mute stamp
expires. This layer remains the mechanism that intercepts and tallies.

The layer exists because the framework's other "learn from surprise" surfaces are all
*just-in-case*. `.memory/` puts its INDEX in the boot digest and asks the model to recall the right
note at the right moment out of a large, always-present context. `note` files a line to
`state/notes.md` that the NEXT run's digest carries forward. The curated rules are advisory prose
in the prompt. All three depend on the model self-detecting relevance; the common failure is
not that the caution is missing — it is that the caution is somewhere in context and does not come
to bear on the turn where it matters. Nothing said "you are about to do the thing that burned you
last time."

A reminder says exactly that — *before* the effect. That timing is the whole feature:
a caution delivered with the observation arrives after the consequence, when nothing can be
avoided. There is deliberately no cheaper passive tier.

## The match target

At the `action` kind — the default, and the only one that can hold — everything rests on
`engine/actionschema.canon(action)`: THE canonical one-line rendering of an action, the documented
thing a pattern matches. (The other kinds match their own targets; see *The trigger kinds* below.)

```
util:fs-ops mv a b            a util call carries its ARGUMENTS (`util:fs-ops` alone
                              cannot tell `mv` from `rm`)
script:store stage --note x   so does a call of the routine's own script
shell: rm -rf build/          the command IS the action
read_file paths=a.md,b.md     the kind that carries a LIST names it — `view_image` too
view_image paths=a.png,b.png  (a multi-image view names every file it looks at)
write_file path=state/x.json  every other kind names its identifying field
memory_write name=n mode=edit a write with several FORMS says which (`actionbrief.MODAL_KINDS`):
                              `replace` (whole content), `edit` (an anchor), `delete`, and for
                              `write_util` also `install` (from a file)
subruns                       a kind with no identifying field is just itself
```

Nothing else is in it: a file's content, an edit's anchor, a report's other fields never are —
only the FORM a modal write takes, so `^memory_write name=\S+ mode=replace` guards the
whole-note rewrite without holding every in-place edit.
A pattern anchored on a rendering no action has can never fire — 41 of 131 live reminders once
were — so the write gate refuses a literal lead that no form produces (`^script name=…`,
`^edit_file anchor=…`) and names the form that exists (`reminder_checks.canon_problem`).

It is untruncated on purpose: matching a pre-truncated string would silently change what a regex
can see as arguments grow. Matching happens with `re.search` against the first
`MATCH_TARGET_CHARS` (2 000) of it, so a pattern says where it anchors (`^util:fs-ops mv `) rather
than describing a whole line. Precision and recall are only tunable if the match target is stable
and legible — which is why `canon` has ONE implementation, shared by the interceptor and by every
surface that shows a person or a model what matched.

## The trigger kinds

`kind` says what the pattern is tested against. It is the one field that decides whether a
reminder can HOLD, because holding is only possible before the thing happens.

| kind | match target | when | holds? |
|---|---|---|---|
| `action` (default) | the canonical action string above | before the action is dispatched | **yes** |
| `result` | the observation as the model is shown it | with the observation | no |
| `prose` | the turn's own `say` | with the observation | no |
| `turn:first` | the opening turn of the run | with that turn's observation | no |
| `turn:finish` | the finish and its summary | at the finish | no |
| `turn:question` | an `ask_user` turn | with the observation | no |
| `turn:answer` | the turn a user reply arrived on (the arrival edge, not "a reply exists") | with the observation | no |
| `turn:error` | an observation reporting failure | with the observation | no |

Everything but `action` describes something that has ALREADY happened, so there is nothing to
prevent and no reason to spend a turn: those fire as a line on the observation tail, the way an
observation-moment rule assist does, and they still count a `fires` and still ask for a
`remind_feedback` label — the tally means the same thing whatever the trigger was.

Each kind is tested at a **hook point** — `rsched/hooks/points.py`, the one table naming every
moment the engine fires at, which the rule assists share (`docs/rule-assists.md`). The mapping is
`points.TRIGGER_POINTS`, and the layer READS it: `engine/remind_points.matching_at` resolves the
kind to its point and asks `hooks/dispatch.at`, so a kind whose delivery the point cannot carry
fires nothing instead of silently never matching, and a pattern that raises while being applied
is one reminder that did not fire rather than a broken turn. A trigger kind and a hook point are
not the same thing: the point says WHEN a hook is tested, the kind says WHAT it watches, so
`result` and `prose` share one point and differ in subject.

Two consequences of the kind being part of the identity:

- the union and the duplicate check dedupe by **(regex, kind)**, not by regex alone. The same
  pattern on two triggers is two different consequences — `^util:fs-ops mv ` as an `action` is
  "you are about to move a file", as a `result` it is "a move just reported something".
- the write gate's canonical-form check (below) applies only to `action` patterns. An observation
  or a `say` is not an action string, so `^exit 2` is a fine `result` pattern and would be refused
  as an `action` one.

A stored record whose kind is missing or unreadable reads as `action` — every reminder written
before the kinds existed meant exactly that, and the store must never be able to fail the run that
loads it. The WRITE gate is stricter: an unknown kind is refused there, because a hook its author
believed watched the observation, silently stored as an action hook, would never fire and the
author would never learn why.

## Setting a hook on ANOTHER routine

`remind {op: add, target: <slug>}` writes the hook into that routine's own local store. It is the
delivery shape a [report](messages.md) already has — the sender writes a file in the target's
directory, the target picks it up on its next run, nothing is started and nobody is interrupted —
with one addition a report does not need: **the target's say**.

| | who decides |
|---|---|
| that the hook exists at all | the owner (the routine that set it), once |
| whether it stays, after any fire | **the target**, and its decision outranks the owner |
| revising or deleting it | the target only — the owner cannot `revise` or `delete` a hook it set on someone else |

A foreign hook's fire says who set it and offers three dispositions, carried on
`remind_feedback` beside the label (one act: the moment the hook fires is the only moment its
usefulness to the target is observable):

- **keep** — leave it live. The default; omitting a disposition changes nothing.
- **mute** — silence it for the rest of THIS run. The definition stays in the store, where its
  owner can still see it; it leaves the live set. The run that muted it is STAMPED on the record
  (`muted_run`) and the next run's live set finds another id there, so the hook fires again and
  can be kept, muted or removed afresh — a stamp rather than a reset at run end, so a crashed
  run cannot leave a hook silenced for good. `keep` clears the stamp, so the holder's last word
  within the run is the one that counts. Until 0.434.0 the mute was written with no stamp and
  filtered out of every later run too: a muted hook never fired again, and because a disposition
  is only ever an answer to a fire, it could never be offered the `keep` that would undo it
  (F697). A mute with no stamp — every one written before that release — reads as expired.
- **remove** — delete it, and remember the refusal: the `(owner, regex, kind)` triple goes into
  the store's `refused` ledger, so the owner's next run cannot set that same pattern again. That
  memory is what makes the target's decision outlast the run it was made in.

Three refusals meet a cross-routine write, and all three are about the TARGET rather than the
sender: its local cap (the cap exists to bound that routine's turns), a live `(regex, kind)` it
already holds, and a pattern it has removed before. A sub-workflow cannot set one at all — it
would bind a run nobody in its tree supervises.

An `owner` of `""` means "mine": every reminder written before cross-routine assignment existed
is its holder's own, and nothing about it changed.

## Retiring a row in another routine's store (the curator's disposal)

A reminder store belongs to its routine, so the curator does not rewrite another routine's
definitions — its channel is an addressed [report](messages.md), read on the owner's NEXT
SCHEDULED RUN. For a routine whose config says `enabled: false`, that run never comes. Four
consecutive curation passes (2026-10-29 … 2026-11-01) recorded the same four rows nobody could
dispose of, and D231 is the operator's answer to it: give the curator a way to retire the row
itself.

`remind {op: dead, target: <slug>, id: rem-…, description: <the reason>}` marks ONE row in that
routine's store **dead**. The row stays where it is, with its whole tally; it stops firing; and
the annotation records who retired it, when, and why:

```json
{"reminders": [{"id": "rem-20260921-024619-1", "regex": "^util:remote ",
                "stats": {"fires": 22, "could_not": 8, "would_have": 6, "didnt": 4}}],
 "dead": {"rem-20260921-024619-1": {"by": "rules-review", "at": "2026-11-02",
                                    "reason": "premise disproved at the source"}}}
```

**Why annotate rather than delete** (the operator's own reason): *a deletion loses the tally that
proves the pattern was too broad*. The row above held 22 actions, 8 of them labelled `could_not` —
the pattern was firing where its consequence could not apply, and that tally IS the evidence for
retiring it. Deleting the row destroys exactly what the pass exists to prove, so `dead` is the
primary act and `remind {op: delete, target: <slug>}` is the fallback for a row with no evidence
worth keeping (one of the four had 0 holds and 0 matches). `reminders.looks_too_broad` still reads
a dead row's tally, which is what keeps a retired pattern citable as evidence afterwards.

**What "stops firing" means.** The annotation is applied where the live set is formed
(`reminders.active`), so one filter covers every fire point: a dead row is not matched, not held,
not tallied, and not shown as in force on the routine's Recipe health section — in the holder's own
runs as much as anywhere else. The marker is a SIDECAR key rather than a field on the record, so
the row itself is never rewritten and the tally has no path through which it could be lost; the
holder's own later writes carry the annotation forward (`engine/remind_write.save_local`), exactly
as they carry a `mute`.

**Authorization is the dial that already exists.** `capabilities.reminders: global` — "the
curator's setting", what lets a routine write the SHARED store — is the grant, asked once through
`GrantPolicy.reminder_denial`. There is deliberately no second gate over it. A routine at `local`
is refused with the dial's own denial, which names `reminders:global`; a sub-workflow is refused
like every other cross-routine write; a row the target does not hold, and a target that is not
installed, come back as the engine note rather than as a failed turn.

**`enabled` is consulted nowhere.** Whether the holder ever runs again is the holder's business,
and a capability that worked only on disabled routines would leave the curator unable to retire
the row in the live routine next door. The target's `keep` / `mute` / `remove` say over a FOREIGN
hook is untouched: that is a routine's answer to a hook someone set on IT, while this is the
curator's disposal of a row in a store it does not own.

## The two stores

Split by BLAST RADIUS; the routing heuristic follows from it: *if another routine made this
exact call, would the same consequence apply?*

| | local | global (curated) |
|---|---|---|
| lives in | `<routine>/state/reminders.json` | `<library>/reminders/<id>.json` |
| reaches | this routine | its REACH: `universal` — every routine whose action matches; `listed` — the routines whose settings list it (`shared_reminders`) |
| written | autonomously | by the curator, each write approved (`remind_confirm`) |
| about | this routine's files, task, state | the util or the action itself (`universal`), or one kind of work (`listed`) |

A curated reminder declares its reach; a record that does not reaches nobody.
**Universal** is for a consequence any caller of that util or action form meets; its anchor
limits it, because a routine that never makes the call never pays. **Listed** is for a caution
that belongs to one kind of work — a push in a published repository, a job on a shared GPU —
which would tax routines doing unrelated work if it reached everyone; a settings pattern
carries the list for its kind (`docs/patterns.md`) and each follower's own `shared_reminders`
holds it.

The global store is a SEEDED library directory like `rules/` and `permissions/`, so it is in the
repo from its first commit rather than appearing on the first write. The Library tab lists
what is in it — and can remove one. That removal is not a nicety: an approval decides what
gets IN; without the removal nothing could take an entry out again short of editing the repo by
hand. Each routine's own tally survives the removal, because it is that routine's evidence.

### Reading the tallies back

The stats are the whole point of keeping them, yet for one release nothing read them: both
stores are engine-written JSON under `state/`, so reviewing a pattern's precision meant opening
a file on the server. The **Recipe health** section of a routine's development view (Develop →
Changes → the routine, `#/changes/<slug>`) shows them beside the recipe-version table, because they answer the same question it does — is this routine's behaviour getting
better — and what changed? One row per reminder in force with this routine's own tally, one row
per rule assist that has fired with its own tally — `fires` and the same four outcome labels a
reminder's row shows (D239) — and a **delete** button on each LOCAL reminder.
Every reminder id the console prints elsewhere (a transcript's `remind` side fields, a message's
concept row) links to ITS row there — `#/changes/<slug>?rem=<id>` — and the view lands on it
(scrolled to the middle, flashed, held while the sections above fill in), because a routine
holding tens of reminders left the reader hunting one row from the top of the page (F832). A
reminder the routine no longer holds says so in a toast instead.

That button is the user's only lever over a local reminder: a run writes one with no approval,
which is what the local rung is for, so without it a bad pattern would keep costing a turn on
every match and the only remedy would be hand-editing `state/reminders.json`. Deleting takes
the tally with it — the tally is about a definition that is going. A curated reminder is the
library's copy and is removed on the Library tab; the row here shows only what this routine
learned about it.

A reminder or a feedback label also renders **on the turn that wrote it**, next to the `note`
pin it rides beside — ⚑ for the reminder, ⚐ for the label. They cost the same nothing and ride
the same any-action seam, so hiding them inside the action-json fold made a run teaching itself
something invisible unless you already suspected it.

Reminders are **born local; shared once earned.** A bad local reminder taxes one routine's
turns; a bad curated one taxes every routine it reaches at its next run, silently. Unsure is
local. The match target usually settles it on its own: a pattern over a util invocation is
probably universal, a pattern over a `path=` into this routine's artifacts is local by nature.

### Curation: how a caution becomes shared

Nothing else looks across the routines' own stores, so the process has an owner: **rules-review**,
the library curator, holds `reminders: global` and runs a `reminders` stage once per pass. It
takes a CENSUS of every reminder on the instance — every routine's store and the curated one,
recounted from the retained transcripts (a util: holds and labels one label per hold, the actions
of its own routine and of every other one its pattern matches, a pattern matching nothing, an
anchor on a util the library no longer holds, a util revised since the reminder was written, and
CLUSTERS of one caution written independently by several routines). Then it triages, fixing the
cause first:

| the census shows | goes to |
|---|---|
| a defect or a trap in one util | an addressed report to global-utils-review; the reminders stay local until the fix ships |
| the engine or an API misbehaving | a report to self-audit |
| a principle of conduct rather than a call | the curator's own rule queue |
| a surprising behaviour whose consequence follows for ANY caller | a curated reminder, reach `universal` |
| a caution for one kind of work | a curated reminder with reach `listed`, plus a report naming the patterns whose routines should list it |
| a dead pattern | `remind {op: dead, target: <slug>}` — the curator retires the row itself, tally intact (below); a re-anchoring it cannot decide still goes to its owner as a report |

It promotes only on evidence — at least three hold-anchored `would_have`, or two routines that
wrote the same class independently; `could_not` on at most a quarter of the anchored holds; a
match target that is a util or an action form; replayed matches in other routines below about one
per routine-week — and afterwards asks each routine whose local copy the promotion replaces to
delete it (a routine's store is its own). Each pass also reads every curated reminder's outcomes
across the routines it reached: a `could_not` plurality means narrow or delete, a fixed util means
delete.

With both stores active the live set is their **union, deduped by regex, local winning**. Same
regex = the same match class, which is the only "same consequence" test a machine can make;
different regexes are different classes and both are shown — inside ONE hold. Precedence never
multiplies turns.

**The tally is per-routine and lives only in the local file** — for a global reminder too, under
`global_stats`. A global reminder's DEFINITION is curated and shared; the evidence about it is
local, because "did this fire uselessly here" is a question about one routine's work. It also keeps
the library from taking a git commit on every fire, from every routine, concurrently.

## The four-way label — what makes a pattern tunable

Every hold is counted as a `fires`; the model labels how it turned out. Riding an action that
was happening anyway, the label costs no turn:

| label | meaning | classifier reading |
|---|---|---|
| `could_not` | the consequence was impossible for THIS action | **false positive** — narrow the regex |
| `would_have` | it was on track and the hold avoided it | **true positive, prevented** — the value |
| `did` | the run went ahead and the consequence happened | true positive, realised — necessary, or the caution is not landing |
| `didnt` | the run went ahead and nothing bad happened | a benign instance, or a soft false positive |

Read off them with no extra instrumentation: false-positive rate ≈ `could_not / fires`; value ≈ the
`would_have` count; cost ≈ `fires`, one turn each. Many fires and almost all `could_not`/`didnt` →
narrow or delete. Recurring `did` → the reminder is not changing behaviour: sharpen the caution or
accept the action and drop it. Recurring `would_have` with low `could_not`, over a match target
that is about the action itself → a global candidate. And `fires - Σlabels` is the count of holds
the model never labelled, which is itself the signal that the layer is being paid for and not read.

**The tally has exactly one automatic reader — and it decides nothing.**
`reminders.looks_too_broad` asks one question of a reminder's own record — after at least
`PRUNE_MIN_FIRES` (5) fires, is `could_not` the plurality? — and when the answer is yes the HOLD
itself carries the evidence: the fire count, the `could_not` count, and the line "revise its regex
or delete it with a `remind` op on this turn". Nothing demotes, retires or deletes a reminder
behind the run's back.

This is not the passive tier the layer refuses. It costs no turn and adds no store: the run is
already stopped, already re-deciding this exact action, and `remind` rides the turn it is about to
take anyway — so the moment the pattern is under review is the moment the evidence about it is
readable. The alternative was what ran for 21 days: 198 holds, 67 of them labelled `could_not` by
the runs themselves, and no code anywhere reading a single one, so the only prune path was the
model spontaneously remembering to go and look. `could_not` is the one label that indicts the
PATTERN rather than the action — `would_have` and `didnt` both describe a reminder doing its job,
which is why a plurality of `could_not`, not a majority of "unhelpful", is the test.

**A label answers one hold, once.** The engine counts the holds of each reminder this run has not
yet had labelled and records a label only against one of them; a label with no hold behind it is
refused in the engine note and changes nothing. Before this, labels were accepted for any live
reminder any number of times: one run labelled a single reminder 75 times, 565 labels sat on 437
fires, and the inflation fell on `would_have`, the very label promotion reads. "This run" is the
hold ledger's own scope (below): a hold from before a restart is still owed its label after it,
because a resumed leg replays the holds and labels in its transcript, in the order the live
turns applied them, before it accepts another.

Labelling is **not** enforced. `remind_feedback` rides every kind, so rejecting an action for
omitting bookkeeping would put the layer in the way of the work — and the schema-storm guard fails
a run whose turns keep needing retries. So the hold demands the label, the engine asks once more
two turns later if it is still owed (`did`/`didnt` can only be known a turn after the action ran),
and what stays unlabelled is visible in the tally.

## Replaying a pattern over the runs that already happened

The tally above is evidence a pattern earns live, one hold at a time, after it is curated. The
other direction is free: a transcript already records the action a reminder would have matched,
the observation that came back and the turn's own prose, so the same matching can be recomputed
over runs that are already finished.

`rsched gate-replay <routine> [--runs N] [--regex KIND=PATTERN] [--json]`
(`src/rsched/cli_gatereplay.py`) replays the routine's live set — or a CANDIDATE pattern nobody
has curated — over its newest archived runs and reports, per reminder, how many turns it would
have fired on, how many of those fires would have HELD, and in how many runs it fired at all; a
pattern that fires NOWHERE gets a row too, because that is the finding a curator came for. The
same pass verdicts each stage's declared `outputs:` checks (`docs/run-gates.md` and
`docs/contracts.md` on `engine/exitchecks.py`) and replays the rule assists of the rules the
routine holds, or of a candidate named with `--rule` (docs/rule-assists.md), so a harness change
can be regression-tested against the archive before any run pays for it.

The matching itself is `engine/gatereplay.py`, and it is PURE: parsed event rows in, a report
out. It replays the engines rather than restating them — the action target is
`actionschema.canon`, the observation target `observations.format_observation`, the pattern test
`reminders.matching` — because a second implementation would agree with yesterday's engine and
nothing else. Only the CLI module reads a routine's run directory, which is what lets the suite
test the replay at all: no test may read the live homes (`tests/production_guard`), so the logic
takes transcripts as INPUT and the tests construct their own.

Two things the archive cannot settle, and the replay says so rather than guessing. A `state` or
`script` exit check reads the filesystem as it is NOW, which says nothing about the tree the
archived run finished against, so it comes back `unknown` — the engine's own rule that a check
refutes a claim only when it KNOWS the output is missing. And the hold BUDGET is per guard
scope live, while the replay reports the first match as the hold and every later one as
`already_held`: the same answer whenever the run was one scope, an over-count of scopes
otherwise.

## The runtime

`rsched/reminders.py` is the store — the record, the two homes, the union, the tally.
`engine/remind.py` is the runtime — interception, the ops, the approval gate — with
`engine/remindfields.py` holding the write gate's own checks, which need no run state. The two side fields
are `remind` (`{op: add|revise|delete|dead, id?, regex?, description?, scope?, reach?, target?}`) and `remind_feedback`
(`{id, label}`, or a LIST of those when several reminders fired on one turn — F925: there is no cap
on concurrent fires and every one is asked for its own label), both modelled on `note`: optional on
ANY kind, no turn cost, filed by the engine.
The normalize seam (`engine/fieldshapes.py`) puts the shapes runs evidently MEANT into those
canonical ones before the validator sees them: a `remind` with neither `op` nor `id` is an add,
and ONE label written as a one-element list, as `{<id>: <label>}`, or under `verdict` / `outcome` /
`feedback` (or as a label value in `disposition`) is the `{id, label}` object — extra keys such as
a `reason` are dropped once both are present. Several labels in ONE field stay refused: the field
is one label, and each further one rides another action of the reply. These shapes, mostly from
the GPT-6.1 routes, cost ~25 schema retries in the week before 2026-11-19; so did `{pattern,
caution}` in place of `{regex, description}`, whose cause was the harness sentence naming them in
those words — it now names the keys.

One turn, in order:

1. the model emits action A;
2. **interception** — `canon(A)` is tested against the live set; a match holds A, records a `fires`
   on every matching reminder, and returns the `reminder_hold` observation instead of A's result;
3. **the ops** — `remind` / `remind_feedback` are applied AFTER that check, so a reminder authored
   this turn can never hold the very action it rode on; the engine note naming what happened
   (`[REMINDERS: added rem-… ]`) rides A's observation.

A `finish` is never held: it does not reach the dispatch path at all (the finish gate is its
own seam; pre-finish is where a [rule assist](rule-assists.md) lands instead).

The interception itself is shared. `engine/hold.py` computes the canonical string once, asks
each source in precedence order — reminders first, because a pattern this routine learned
about this action is more specific than a standing principle — and returns the FIRST hold, so
the model is stopped once per action however many sources match. The per-run ledger is keyed
`(source, key)`: on a bare key the two layers would cannibalise each other's single allowed hold.
A reminder's key is its ID, a rule hold's the canonical action string (below). Its side fields ARE
applied, before that gate — the last turn of a run is very often the one the engine asked for a
`did`/`didnt` label on; dropping it there would throw away the evidence the layer exists to
collect. If a finish guard sets the finish aside, the engine note rides the guard's own message.
The model re-emits that finish with its side fields intact, so each field's payload is applied
at most once per run (`remind.apply_ops`, keyed per FIELD) — except an op whose curated approval
got an ask-back (below): nothing was applied, so the finish that carries it again re-submits it.
And such a finish never STANDS over the operator's question: a finish that stands carries no
observation for their words to ride, so the finish gate sets it aside like a user message that
arrived while finishing (`finishgate.check_finish`, `asked_back`) — except on the spent reserved
finish turn, which ends the run with the approval left open as deferred.

**Who owns the tally.** `reminders.record` is the only writer of a stat and works off DISK, doing
its own read-modify-write; the engine's in-memory set owns the DEFINITIONS, because this run's ops
are what changed them. `engine/remind._save_local` keeps the halves apart when it rewrites the
file. Collapsing them either way loses data: writing memory's stats back rolls every fire this run
recorded back to its boot-time value, while reading definitions from disk would discard the op that
prompted the write.

Two rules keep the layer from eating the run:

- **One hold per REMINDER per run.** A reminder that has held is remembered by its id, so
  neither re-emitting the SAME action (the confirmation to proceed) nor a REWORDED one is held by
  it again: after the first hold the caution is in the run's context, and a second hold on a
  different string teaches nothing. Until this was keyed per reminder it was keyed per action
  string, and a run that changed a command after a hold was held again on the new string
  (scheduler-builder 20261105 T242: *"Changing the command changed its string, so both fired
  again. Re-emitting verbatim"*; ~39 hold re-emits over four self-audit runs). A reminder that
  has NOT held yet still holds an action an earlier one also matched, and the hold names only
  the new caution — so `fires` counts the holds the run was actually shown, and each owes one
  label. This is the shape the claim VERIFIER already uses (at most one challenge per claimed
  line per run) and for the same reason: a model and a gate that both refuse to yield would
  livelock a run into a dead budget. A RULE assist's pre-action hold keeps its per-string key:
  each assist already fires at most once per run (`assist._fire`), so it never had this defect.
  The premise — "the caution is in the run's context" — ends when a compaction ELIDES the
  middle of the conversation, so that compaction re-arms every spent reminder hold
  (`hold.after_compaction`, read by the live loop and by a resumed leg's rebuild alike; F1026).
- **One hold per action**, however many reminders match.

"Per run" is the GUARD SCOPE every once-only guard shares (`engine/guardscope.py`): a routine's
whole run, every leg of it — and a conversation's current REPLY, because each reply is a new task.
The ledger lives in memory but is not reset when a run resumes: a resumed leg rebuilds it from the
holds its transcript recorded (a hold's observation needs no extra field — its kind names the
source, its `reminders` the ids it spent, `action` a rule hold's string), so a confirmation given
before a restart still stands after it.
Before this, every resumed leg started the ledger empty and held the confirmed action again. In a
conversation the leg after an authored finish — the reply the user read — opens the next reply,
and its holds start fresh; a reply interrupted and resumed is still that reply.

The live set is read ONCE, at construction, then kept in step with the run's own ops — the composed
prompt is append-only under the caching contract, so a store that changes between runs never
rewrites a within-run prefix.

A held action executed nothing; two counters follow from that. It does not count toward
`executed_actions`, so the fabrication guard that rejects a `finish(ok)` before anything ran is not
satisfied by a hold — on a resumed leg too, where the counter is rebuilt from the transcript. And
it does not spend an `allow once` grant: those are spent by USE, not by attempt (D65/D76) —
spending one on a hold would deny the re-emitted action that the hold's own contract calls the
confirmation to proceed.

## The capability

Two settings in `capabilities:`, both the person's per routine — no permission stands behind
either:

```yaml
capabilities:
  reminders: none | local | global   # none: off · local: applies its own and the curated ones
                                     # that reach it, writes its own · global: also writes the
                                     # curated store (the curator's setting)
  remind_confirm: always | creations | never   # who approves a curated write
```

The dial governs AUTHORING. Reading a curated reminder needs no dial of its own: the operator
approved every one of them; its reach says whom it holds.

**`local` is ON by default** (`DEFAULT_CAPABILITIES` and every settings pattern): a caution a
run leaves itself about its own actions is ordinary conduct rather than a privilege — a layer
nobody switches on is a layer that never learns anything. `global` is the curator's — rules-review
holds it — and even there every write needs the operator's approval.

Where the layer is switched off entirely, the two side fields are **projected out of the action schema entirely** (`kindsurface`), so a
run that cannot use them cannot generate them; `validate_action` refuses one that arrives
anyway — including on an always-available kind like `report`, because the gate rides the FIELD, not
the kind.

`remind_confirm` is its own dial rather than sharing `confirm` (write_util) or `rule_confirm`
(write_rule), for the same reason those two are separate: a new curated reminder starts
interrupting routines that never asked for it. The approval question names its reach. `creations` splits the ladder where the blast radius does — a NEW
global reminder asks, revising or deleting one only changes something already approved. A
sub-workflow cannot touch the global store at all (it binds every routine, so it is a top-level
decision); a curated write is committed to the library repo like any other library write.

An **ask-back** on that approval — the run view's reply that decides nothing ("is that pattern
not too broad?") — reaches the run at once, as the `[REMINDERS: …]` note on the action that
carried the op: the operator's words, and the instruction to carry the same op again (as it was
or revised), answering them in that action's `say`. Nothing reaches the curated store on it. The
re-submission replaces the open approval because its subject is the reminder id the question
names (`interact.handle_ask`); no unrelated ask can resolve it. A plain reply that is neither
approve nor decline is still held as a delayed message while the run waits (D38).

A denied scope routes to an access request (`reminders:local` / `reminders:global` are grant
entities), so a run that keeps needing the curated store can ask for it instead of going quiet.

## Guardrails on what a run may store

Two tiers, because they can be checked at different times. At the **write gate** — inside the
schema-retry cycle, so a malformed op is corrected before it becomes a turn rather than dropped
silently afterwards:

- the pattern must compile, be at most `MAX_REGEX_CHARS` (200) long, and must NOT match the empty
  string — `.*` and `(a?)*` would hold every action the run ever takes;
- a literal lead must be one the rendering produces (the match target above);
- the caution must say what the consequence IS — and it is stored at most
  `MAX_DESCRIPTION_CHARS` (400) long, **clipped rather than refused**: see below;
- a curated `add` names its reach; a local op carries none.

**The description cap does not cost the turn it rode on.** `remind` is advertised as riding any
action for free, so refusing the whole action over an over-long caution charged exactly the turn
the field exists to avoid — and it was the commonest schema refusal in the fleet, several times a
run's first error. The engine now stores the first `MAX_DESCRIPTION_CHARS` and TELLS the author,
in that action's own `[REMINDERS: …]` note: how long the caution was, where the stored one ends,
and the tail that is on the transcript only, so the reminder can be revised in the same run if
that tail was the point. The cap itself stands — a hold shows its caution in a scarce moment, and
an essay there is worse than a sentence. The sibling `note` field settles the same tension the
same way (`engine/notes.clip_notice`). A RECORD already on disk is still refused by the full
check: the linter has no turn to save and no author to tell, and a caution stored past the cap
would reach every routine that holds it.

**Both caps are stated in the schema the run is sent** (F680): `engine/schema_remind.py` builds
the `remind` / `remind_feedback` field definitions and interpolates `MAX_REGEX_CHARS` and
`MAX_DESCRIPTION_CHARS` into their own descriptions, so the number a run reads is the number that
bounds it. Until 0.433.0 neither appeared there and the only way to learn a limit was to be
refused by it: three routines hit the description cap in one window, each curating correctly and
each losing a turn, and the run that shipped this paid it a fourth time on its own first
reminder. Both the clip notice and the stored-record refusal show the overflowing tail — that
part was never the gap.

`reminder_checks.py` holds these; the library linter applies the same ones, cap included, to what
is already in the curated store — an approval is not a syntax check. The Library tab lists every
record there, a record the engine skips included, so a bad one can always be taken out.

And at **apply time**, reported back as the engine note on that action's observation, because each
needs the live store the validator does not have:

- the local store is capped at `MAX_LOCAL` (40) — a runaway backstop, not a quota: every live
  reminder is tested against every action, so an unbounded store taxes every turn forever;
- a duplicate pattern is refused **within the same store** (revise the one that is there). Across
  stores it is allowed, because a local reminder shadowing a global one with the same pattern IS
  the union's precedence — and promotion passes through exactly that overlap. For the curated
  store "the store" is every record in it, not only the ones that reach the writing routine: a
  `listed` reminder it does not list still owns its pattern there, and its id — which a new
  entry once took, overwriting it;
- an unknown id, or a `revise` that tries to move a reminder between scopes. Which store answers
  for the id is the op's own `scope`: the live set first, and when that misses AND the op says
  `scope: global`, the curated store itself. It has to be, or a `reach: listed` record is
  **permanent** — it is in no non-listing routine's live set by construction, so a curator that
  does not list it could never name an id a `delete` would accept, while its own recipe assigns
  it exactly that act. The reach gate decides when a record FIRES, not who may curate it. The
  two misses read differently on purpose — "is in the shared store" names the library, "is live
  for this run" names this run's set and points at `scope: global` — so a typo and a reach gate
  are never confused. Resolution is all that widens: the dial, the approval and the commit below
  are asked about the target exactly as before;
- a `revise` or `delete` of a CURATED reminder by a routine whose dial stops at `local`. The
  write gate can only ask about the scope an op names, and a revise or delete need not name
  one — so the dial is asked again about the store the target lives in. Without it a routine
  that merely reads the curated store could rewrite or remove an entry every routine reads.

Two more hold regardless of when a reminder arrived: a pattern that stops compiling — a hand-edited
file — never fires rather than raising; an id that is not a plain `rem-…` id is refused
wherever it would become a filename. The store must not be able to break a run; the library is
a git-synced multi-writer directory, so a record's own `id` field is untrusted input.

The regex is matched against at most `MATCH_TARGET_CHARS` (2 000) of the canonical string, and
for at most `MATCH_TIMEOUT_S` (50 ms), both in `rsched/remind_match.py`: the match runs on the `regex` package, whose search takes a
timeout, because a bounded SUBJECT does not bound the time — a model-authored pattern that
backtracks catastrophically would otherwise stall the hold check every action passes. A pattern
cut off reads as not firing, the same answer as one that no longer compiles; the write gate
compiles a new pattern on the same engine, so what it accepts is what the match runs.

Promotion is an `add` at global scope with its reach, then a `delete` of each local copy: the
evidence is per-routine and starts fresh in the new store, which is honest about what the tally
means. A `revise` cannot move a reminder between scopes.

## Where this sits

One rung of the ladder `note → reminder → memory → rule`, each raising ownership and blast radius:
a note is this run's, a reminder is this routine's (or the library's) and fires at a moment, a
memory note is recalled by the routine, a rule binds every holder. It is also one half of a shared
mechanism — a deterministic predicate over the situation that surfaces a caution through the
between-turn feed and lets the model re-decide — whose other authorship faces are library-curated
triggers and the run's own archived history feeding the same interception seam.
