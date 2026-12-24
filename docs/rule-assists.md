# Rule assists — surfacing a curated rule at the moment it applies

A general rule is prose the model has to notice the moment for. Most of a rule's length is
that noticing — the "when" scaffolding it holds and matches against the situation in front of
it — and the realistic failure is not a run that refuses a rule. It is a run that means to
follow one and forgets it at the moment it applies.

An **assist** externalizes the noticing. It is a `(moment, predicate) → line` declaration in a
rule's own frontmatter: a deterministic check over the SITUATION that surfaces the rule's
operative line exactly when the rule becomes relevant.

This is the library-curated half of the same relevance-trigger layer the
[consequence reminders](reminders.md) are the self-authored half of. Same idea, different
author: there the model learns a pattern from its own surprise, here the library states one
deliberately. They are not two mechanisms.

## Why timing and not enforcement

It is tempting to CHECK a rule instead — decide mechanically whether a run complied, and flag
it when it did not. For a few rules that works. For most it is impossible, and the reason is
worth stating precisely, because it is what makes assistance the primary mechanic rather than
a consolation prize.

**A mechanical check is a function of the trace a run leaves behind.** It can separate
compliance from violation only when the two leave DIFFERENT traces. For most rules they do
not. Take `fix-the-cause` — "a correction or a failure names a cause to remove". Two runs face the same
failing test: one traces the cause and installs a general prevention, the other patches the
symptom. Both produce the same observable trace — a diff that turns the check green, a passing
test, a plausible summary. Whether the fix addressed the cause is a fact about the space
of FUTURE inputs the diff will face, and it is not observable now. No predicate over the trace
can tell those two runs apart; the evidence a checker would need does not exist.

Enforcement has to grade the REASONING, and reasoning is never in the trace. Assistance only
has to detect **the moment the rule becomes relevant** — and relevance is a property of the
SITUATION, which is in the trace. So: *the rule you can never check, you can still time.* You
cannot decide whether a fix hit the cause; you can detect with certainty the moment it matters
— code being edited right after a failed check — and say "trace it to the cause" right then.

That is why every rule has a usable assist, including the judgment-tier rules that have no
compliance check at all. The impossibility result blocked grading, not timing.

## The rule factors; it does not shrink

A rule's prose does double duty today: teach the model to notice the moment, and say what to
do once it applies. An assist takes the first duty off the model, so the message at the moment
condenses to the second — one pointed line. The rule itself keeps its full rationale and
caveats, read on demand with `read_rule`, and the surfaced line always names that route.

| part | was | becomes |
|---|---|---|
| the trigger | "when…" scaffolding the model held and matched | a deterministic predicate — off the model entirely |
| the operative line | buried in the body | the surfaced payload, short, shown only when relevant |
| the full rationale | permanently resident in the run's attention | on-demand reference behind the trigger |

Two caveats, or the condensation misfires. **Terseness is earned by trigger precision**: a
short line fired at the wrong moment is worse than the full rule read deliberately, because a
run trusts a fired assist to be relevant. And the payload line is **authored deliberately as
its own field** — never auto-truncated from the body — because the caveat-heavy rules
(`write-as-the-principal`: detectors are not ground truth) are exactly the ones a machine-made
excerpt would misrepresent.

## The declaration

In a rule's frontmatter, beside `effect:` and `tags:`:

```yaml
assists:
  - id: on-a-second-failure
    moment: observation
    predicate: repeated-failure
    payload: remind
    line: >-
      This step has now failed twice. Stop tuning it: say what both failures actually report,
      then change route.
```

Named `assists:` and not `triggers:` because `routine.yaml` already has a `triggers:` key —
the events that FIRE a run (`rsched/scheduling/triggers.py`). Different concept, same word; one name per
concept is worth more than matching the note this was designed from.

A rule declares a check by NAME. The predicate itself lives in
`engine/assists/assist_predicates.py`, because a rule is prose in a git-synced multi-writer
directory and must never be able to ship code. The registry is what the linter validates
against, so a predicate removed from the engine turns every rule declaring it into a loud lint
error rather than a silently dead assist. Each predicate declares the moment it answers at,
and a rule asking a pre-finish question at an observation is refused: the situation it wants
to read is not there yet.

Validation runs in `lint_rule_text`, which means one call covers all four authoring surfaces —
the `write_rule` action (before its approval ask), the Library tab's PUT, `rsched lint`, and
the per-rule `problems` the Library page shows.

## The eight moments

| moment | fires | delivery | payload | cost |
|---|---|---|---|---|
| `pre-action` | on the action about to run | the action is HELD | `hold` | one turn |
| `observation` | on the observation that just came back | a tail on that observation | `remind` | none |
| `boundary` | at a turn boundary | an appended `ENGINE NOTE` | `remind` | none |
| `spawn` | on a child run just started | an appended `ENGINE NOTE` | `remind` | none |
| `child-exit` | on a child run's hand-back | an appended `ENGINE NOTE` | `remind` | none |
| `pre-finish` | as the run tries to end | a finish-gate deferral | `remind` | one turn |
| `run-end` | once the run's result is written | a line in `state/notes.md`, for the NEXT run | `note` | none |
| `restart` | as the DAEMON exits under a live run | a line in `state/notes.md`, for the NEXT leg | `note` | none |

**`spawn` and `child-exit` are RUN-TREE moments, not turn moments** — one for each end of a
child's life. They fire where the engine delivers the child's row to its parent
(`engine/control.announce_started_subruns` and `announce_finished_subruns`), and they were the
first two of the hook registry's four dead points to acquire a mechanism, because the operator's
brief named that traffic first: *"Messages between runs, their children, and the user should
implement hooks"*. Each note lands AFTER the row it is about, never before: a rule commenting on
a hand-back — or a brief — the model cannot yet see would read as a claim about something
absent. Both carry the same once-per-run budget as every other moment, which is what keeps a
parent of four children from reading one line four times.

**`run-end` is the only moment whose line is not for the run that fires it.** The run is over and
its result is written, so there is no model left to remind — which is why its payload is `note`
and not `remind`. The line is appended to `state/notes.md`, the channel whose tail every state
digest already renders, so the NEXT run reads it in its opening prompt without anything new
having to be composed. It fires in `engine/loopend.finish_run`, after `result.md` and before the
autocommit, so a note written for the next run is committed with the run that learned it; a
rewind rewrites `result.md` without going through `finish_run`, so it cannot re-fire. The
question a predicate here answers is therefore narrow: *what does the next run need that this
run's summary will not carry?* — a child terminated mid-work being the first such thing, since
its output is on disk and nothing in the next prompt says so.

`spawn` is the one run-tree moment where something can still be CHANGED: a running child cannot
be re-briefed, only killed and started again, so a rule there reads the brief back while that
is still worth doing. `child-exit` can only shape how its hand-back is used. `spawn` fires once
per child, at the first boundary after it started — the boundary itself runs every turn, and the
child keeps running for many of them.

**The moment and the payload are coupled, not free to combine**, and the linter enforces it.
A chosen action can only be reached by STOPPING it — "remind and let it run" is not
expressible once the action is emitted — so `pre-action` can only hold. And the free moments
have no action in hand, so they have nothing to stop. A rule that pairs them wrongly is
refused at authoring time rather than silently never firing.

**What a fire LOOKS LIKE in the console** (F591). A fire used to be invisible to a person: a
`pre-action` hold rendered as an ordinary collapsed result fold, so the one row whose whole job
is to be re-read sat behind a click, and the rule's slug was dead text in the middle of its
prose. The transcript now draws a STRIP on every row whose payload names a rule, outside the
fold — `static/components/concept-rows.js` `ruleFireStrip`, styled in `static/obs.css` in the
same SIGNAL palette the held row wears, with the held variant carrying its full weight and ⦿
marker. The strip reads `<rule>/<id>`, the rule linking to its own prose at
`#/library/rule/<slug>`, so the full text is one click away rather than one `read_rule` away for
the person watching. The slug comes from `assists` — the field every carrying event already
names for the resume rebuild (see Guards) — and from nowhere else: linking a concept by
pattern-matching prose would make a rule called `work-order` a false positive in every say line
on the instance, which is why `components/conceptlinks.js` links only from structured fields.

`observation` and `boundary` are free: they append to a message the run was getting anyway.
`boundary` uses the same carrier a mid-run rule binding already does — `enginenote.append`,
the ONE seam that puts an engine-authored message into a live run, which writes the live
message and the transcript record from the same string so a resumed leg replays the note the
model actually read — and both are append-only, because the composed prompt is a
caching contract.

**`pre-finish` costs a turn, and has to.** A line surfaced as the run ends is a line nobody
can act on, so the finish is set aside and the model gets one more turn — the shape the finish
gate's five other rungs already use. It carries their two guards (never a child run, never the
reserved finish turn, which would force-finish the run with an engine string) plus one of its
own: a run may be held at its finish by an assist **at most once, ever** — once per reply, in a
conversation (see Guards). A rule may ask for an ending to be reconsidered; it may not
negotiate over it.

### The shared hold seam

`pre-action` feeds the SAME interception the [consequence reminders](reminders.md) use —
`engine/loop/hold.py`, extracted when this second caller appeared. Two things go wrong if each
layer owns its own:

**The ledger key.** A hold is remembered so re-emitting the action is the confirmation to
proceed. Keyed on the bare action string, a reminder holding `util:fs-ops mv a b` would
silently spend the rule layer's only hold on that same string, and the rule's caution would
never be seen. The key carries the SOURCE, so each layer has its own budget — and each
picks what it is once per: a reminder its id (once per caution per run, whatever the
string), the rule layer the action string (its assists fire once each anyway).

**One interruption per action.** However many sources match, the model is stopped once —
the anti-livelock reasoning applies to every source together, not to each layer — so precedence resolves
it rather than queueing a second hold behind the first. Precedence is
specific-before-general: a reminder is evidence THIS routine gathered about THIS action, a
rule is a standing principle that applies to everyone, so when both fire the run hears the one
it learned itself.

**A third source: provenance** (`engine/reminders/provenance.py`, D259). Once a util whose header
declares `ingests:` has brought outside content into the run, the FIRST outbound action — a
sending verb, a reserved channel, a `shell` — is held once per guard scope, naming where the
content came from. It is asked last (specific before general, and it knows nothing about the
action but its direction), its ledger key is one key for the whole scope, and its label is
tallied under `provenance/outbound` beside the assists' own.

`hold.is_hold(obs)` is the predicate two counters depend on: a held action grounds no finish
(live and rebuilt on resume) and spends no allow-once grant. It was a string literal tested in
three modules, one of them negatively — exactly the check a second hold kind walks past.

## Guards

An assist fires **at most once per run**. That is the rule the hold ledger `loop.holds` (one
hold per reminder on each action string until it runs, and per rule-held action string) and the claim verifier's `_challenged` set (one challenge
per claimed line) already apply to their own interventions, and it exists for the same
reason: a trigger that can fire twice on one situation livelocks a stubborn model into a dead
budget.

"Once" is per GUARD SCOPE, defined once in `engine/loop/guardscope.py` (operator decision,
2026-10-01): a routine's whole run, every leg of it, and a conversation's current REPLY — each
reply is a new task, so the leg after an authored finish starts the guards fresh, while a reply
interrupted and resumed is still that reply. The ledgers live in memory, so a resumed leg
REBUILDS them from its transcript, the way it rebuilds the files the run has seen. For that,
every event that carries an assist's line names it — `assists` on the held action's
observation, on an observation whose tail carried a line (the observation-moment assists are
asked before their observation is recorded, so the record can say so), on a boundary
`ENGINE NOTE` and on the pre-finish deferral, which is also marked `assist`. Before this, every
resumed leg started empty: an assist that had fired could fire again, and an ending a rule had
already deferred was deferred again.

A predicate that raises is **inert, never fatal**. A library document names the check; the
run's work is not this layer's to lose.

Every fire is counted, per assist, in `state/assists.json` — engine-written, in the same stat
fields a reminder's tally keeps: `fires` plus the four-way outcome label (`rsched/reminders/assist_stats.py`
owns the file and is its only writer). At the free rungs the count alone answers the question
precision is reviewed by — which assists fire, and how often — so a trigger that fires
constantly is visible before anyone promotes it to a rung that costs turns. At the `hold` rung
a turn IS spent, and `fires` minus the labels is how many of those turns bought no evidence at
all. One vocabulary on purpose: the read model, the console's table and the prune check all
read `reminders.store.STAT_FIELDS`, so there is no second spelling of `could_not` to learn.

## Replaying the assists over past runs

`rsched gate-replay <routine> [--rule SLUG]` also replays the rule assists — those of the rules
the routine holds, plus a CANDIDATE rule named with `--rule` — over its archived runs
(`readmodels/gatereplay_assists.py`, pure, beside the reminder and exit-check halves in
docs/reminders.md). Each predicate is asked through its own code over a situation rebuilt from
the transcript up to that moment, under the live guards: once per run, one pre-finish deferral,
the user-replies watermark re-seeded at every leg's arrival (a resumed leg opens with an engine
note recorded `replay: false`), the failure tally before the observation moment. Per assist it
reports the runs it WOULD fire in beside the runs the record says it DID (`assists` on the
carrying events): `gained` is a fire the record lacks — usually a run from before the rule held
the assist — and `lost` a recorded fire the replay cannot reproduce, which is the regression
signal. A predicate that reads the WORLD as it stood then (a working tree, the report store, the
notes files, the whole transcript at once, a child's composed brief, a close-out's kill count,
a daemon exit) is listed `not replayed` with that reason (`NOT_REPLAYED`), never guessed; the
`REPLAYED` set and that table cover the registry exactly, pinned by its test.
`capability-denied` replays only the refusal that came back as an observation — one at the
validation seam leaves no event — and its row says so (`PARTIAL`).

## Not a capability

An assist is part of the rule, not a permission of its own. The user already decided this
routine practises this rule — `effect.when` is exactly that decision — and an assist changes
only WHEN its line is read, never what the routine may do. Nothing here can reach a routine
that does not hold the rule — mid-run included: a rule the user binds to a live run brings its
assists with the note that delivers its prose, and one they unbind takes its assists with it
(`assist.rules_bound` / `rules_unbound`, called from `engine/loop/switches.py`). An unbind that left
them firing had the rule still holding actions and deferring the finish of a run it no longer
bound.

`DEFAULT_RULES` is not empty, so this layer is live in most routines from the day it ships —
which is why precision, not coverage, is the budget, and why only four of the nine
assists cost a turn (the one `hold` and the three `pre-finish` reminders).

## The payload axis, and what exists

`remind → hold`, ascending, plus `note` for the moments with no model to remind (`run-end`,
`restart`). Each rung needed a channel that had to exist first: `remind` the observation tail and
the engine note, `hold` the pre-action seam (`engine/loop/hold.py`, shared with the reminder layer),
`note` the next leg's `state/notes.md`. The design note's middle rungs — `scaffold` (pre-filling
a draft for the model to work from) and `do` (performing an authored action) — are deliberately
absent: an enum value the engine does not honour would be a lie in the library's own contract.
`PAYLOADS` names what works. (Performing an authored action at a hook point is the HOOK seam's
`action` payload, `engine/actions/perform.py`, not a rule's.)

## Reaching a live instance

The seed sync is ADD-ONLY: it installs a rule the live library is missing and never overwrites
one, so a local edit always wins. Every seeded rule already exists live, which means **a
frontmatter block added to `library-seed/rules/*.md` reaches zero instances on its own.**

What carries it across is `rsched/library/seed_assists.py`, run at every daemon boot from
`cli/daemon.py` right after the file-level sync: a RECURRING carry at the granularity the problem
has, the ENTRY. It inserts the seed entries a live rule is missing and never touches one it
has, never resurrects an id the rule's git history shows somebody removed, never creates a
missing rule, and edits nothing but the `assists:` block — a rule with no block at all gains
one before its `tags:` line. So a NEW declaration needs no migration of its own: adding the
entry to the seed is the whole delivery, and `test_assist_memory.py` pins that route for the
newest one.

Each batch of assists USED to need a one-shot `MIGRATION(expires=…)`, and three of them
shipped before the recurring carry replaced the shape; like every migration here they were
deleted once they converged. The reason the per-release one-shot had to go is in
`seed_assists.py`'s own docstring: `migrate_rule_assists` refused a rule whose live copy
already declared a block, so the very first batch it carried made it unable to carry the
next — and the hook point would have shipped dead exactly as `evidence-discipline`'s did for
three releases. A one-shot is still the right tool for a seed doc whose PROSE must change on a
live instance, which the entry carry deliberately never touches.

## The nine assists

| rule | moment | predicate | why this moment |
|---|---|---|---|
| `decision-record` | pre-finish | `notes-outgrew-memory` | the run's notes have piled up faster than its memory took them in — `state/notes.md` has gained ≥ 40 stamped lines since the newest `.memory/` note was written, or `.memory/INDEX.md` catalogs more than 25 notes (D260a, `engine/assists/assist_memory.py`). The finish is the last moment the knowledge is still in context, and the run's OWN `memory_write` this run silences it, so a run that already consolidated is never nagged. The two numbers are set off the live fleet, where 30 of 32 routines carry a zero backlog and the median index holds 9 entries — a healthy notebook never reaches either |
| `git-checkpoint` | pre-action | `uncheckpointed-repo-write` | the first edit into a git repo the ENGINE does not version — it commits its own working directory at run end, a granted project repo has no undo point unless the run makes one |
| `fix-the-cause` | observation | `repeated-failure` | the same step has now failed twice; a third attempt at the same route would be tuning rather than diagnosing. A util or script may DECLARE a documented non-zero exit as informational (`informational-exits: 2` on its docstring header, read from source without running it) and those codes never count — a status poll of a detached gate returning its documented "not finished yet" is the tool working as designed, and a rule that fires on healthy behaviour trains a run to dismiss it (F711, `engine/observations/exitgate.py`). Only the exact declared codes stop counting, and only when the exit is the ONLY thing wrong with the observation |
| `fix-the-cause` | boundary | `user-corrected` | a correction has just landed; "what standing preference does this imply" is answerable now and stale later |
| `ask-policy` | observation | `capability-denied` | a call was just refused for a missing grant; the access request is the next step — never a reason to finish partial |
| `ask-policy` | boundary | `asks-piling-up` | several decisions are waiting on the user, which is the shape the rule is about |
| `interface-craft` | pre-finish | `rendered-output-unseen` | the run wrote a page, a picture or a document people will look at and never looked at the rendered result |
| `outcome-first` | boundary | `outcome-questioned` | a person's words — at boot, between runs, or mid-run — question what the routine PRODUCES ("do you even…", "zero interviews", "you need to get better"); answered then with the outcome and a change to what produces it, never with another self-check, which is what every such complaint had turned into before (engine/assists/assist_outcome.py — a plain vocabulary over the person's own words, read only when they spoke) |
| `problem-routing` | pre-finish | `unclosed-delivered-report` | the run was handed work by another routine and is ending without answering it — after the finish nothing is left that can close the row but a person reading the ledger |

`git-checkpoint` is the rung the design note reserves for HOLD: a crisp pre-action predicate
AND an irreversible cost to skipping. It fires on the FIRST such write only, which is what
makes "no checkpoint yet" true without having to DETECT a checkpoint commit — that happens
inside a util or a shell command, where the engine sees a command string and an exit code and
nothing more. It is overridable like every payload: re-emit the action and it runs.

A tree clean at HEAD is already an undo point, so a write into one is not held — and it stays
one for the whole run, because HEAD restores what the run found. The predicate remembers each
repo it found clean (`loop.assist_undo_points`); asking `git status` afresh at every write read
the run's OWN first edit as uncommitted work, and held its second edit into the same clean repo.
"The whole run" spans its legs: the finding is named on the observation of the write the check
let through (`undo_point`), and a resumed leg rebuilds the set from it — the same false hold
otherwise came back one restart later.

Two predicates read signals the engine already keeps, which is why they are cheap:
`asks-piling-up` reads `ctx.asks_deferred` (the churn telemetry for a decision thrown over the
wall), and `unclosed-delivered-report` reads
`ctx.reports_open`, which the inbox drain
fills and the `report` handler empties as each `answers` lands. That last one is bookkeeping
the engine was already doing either side of the question, so the predicate is a truth test
rather than a search: it cannot fire on a run that has already replied, and it cannot miss one
that has not. It is carried across a resume like the counters, because a run held at its own
finish and handed one more turn must still know what it owes.

## The outcome label for a hold

The four-way outcome label (`could_not` / `would_have` / `did` / `didnt`) that tunes a
consequence reminder is wired to the `hold` rung (D239). At the free rungs there is still
nothing to weigh — no turn is spent, and the fire count answers which triggers fire and how
often — so the label is asked for exactly where a turn IS spent.

The price that bought it: the one `hold`-payload assist in the library,
`git-checkpoint/before-the-first-repo-edit`, stood at 31 / 31 / 10 fires in
`llmsectest-weekday`, `self-audit` and `routine-improver` — 72 turns, with no way to tell a
useful hold from a false positive, which is the one number that decides whether a trigger keeps
a turn-costing rung.

It is four coupled parts, and had to be all four together, because until every one landed the
label had nowhere to go:

- **`remind_feedback` routed by id SHAPE** (`engine/assists/assist_label.py`). One side field carries
  both layers' labels: a reminder id cannot contain `/` and an assist key always does
  (`<rule>/<assist id>`), so the shape decides the route and an id of neither keeps the
  reminder layer's refusal. Before this it answered an assist key with "no reminder … is live
  for this run".
- **`state/assists.json` in a reminder's stat fields** (`rsched/reminders/assist_stats.py`), grown from
  an int per key by a one-shot boot migration that kept the int as `fires` — the fires already
  counted are the denominator the labels are read against.
- **the health read model and its table** carry the four columns beside `fires`
  (`readmodels/health_cautions.cautions`, `static/views/routine-health.js`), the same columns a
  reminder's row shows and reusing its classes.
- **the `assist_hold` observation asks for the label** the way `reminder_hold` does
  (`engine/observations/obs_hold.py`): the hold names the assist key to carry, the four labels and their
  gloss, on the turn the run is re-deciding the action anyway.

A label answers one hold, once (`loop.assist_owed`, rebuilt across a resume beside the hold
ledger it pairs with) — a label with no hold behind it is evidence about nothing. The channel
is `remind_feedback`'s own, so a routine whose `reminders` dial is `none` cannot label an
assist hold either: the field is projected out of its schema entirely, and its holds show as
unlabelled fires.

`scaffold` and `do` still need a helper channel that does not exist.

**There is no `ledger-untouched` any more** (P1, 2026-11-06). `decision-record` used to hold a
pre-finish assist that deferred a finish until the run had appended to `LEDGER.md` — which put
the engine's own voice behind a bookkeeping write, overruled recipes that said "no ledger", and
cost a turn on every run that changed anything. The engine now writes that entry itself, from
the finish summary (`engine/finish/ledgerentry.py`), and seals the file against the run, so the moment
the assist watched no longer exists; the predicate, its declaration in the seed and live copies
of the rule, and its tests were removed together. A predicate that reads the message list
silently stops working on exactly the long runs that need it most — still the reason the
remaining predicates read the engine's own records instead.
