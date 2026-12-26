# Consequence reminders: a caution that fires at the action

A **reminder** is `(trigger → consequence)`: a pattern, the kind of moment it is tested against, and
the short caution a match is worth interrupting for. At the default kind, `action`, a matching action
is held before it executes. It does not run, the model is shown the caution, and it decides again.

A routine writes reminders for itself. It may also set one on another routine (`remind.target`); the
hook then fires in that routine's runs, and that routine decides on each fire whether it stays.

The layer exists because the framework's other ways to learn from a surprise depend on recall. The
memory index sits in the boot digest, a `note` files a line, the general rules are prose in the
prompt, and each needs the model to notice on its own that one of them applies now. A reminder is
shown before the effect, when the consequence can still be avoided. A caution that arrives with the
observation arrives too late to prevent anything.

| what | where |
|---|---|
| the record, the vocabulary, the routine's own store, the tally | `reminders/store.py` |
| the curated store in the library | `reminders/curated.py` |
| the live set of one run | `reminders/liveset.py` |
| retiring a row in another routine's store | `reminders/dead.py` |
| what a pattern and a caution may say | `reminders/checks.py` |
| what fires and what a fire shows | `engine/reminders/layer.py` |
| the ops, the labels and the approval gate | `engine/reminders/ops.py`, `engine/reminders/write.py` |
| the grammar of the two side fields | `engine/reminders/fields.py` |
| the seam that stops an action | `engine/loop/hold.py` |

## The two side fields

Both ride any action, cost no turn, and are applied by the engine:

- `remind`: `{op, id?, regex?, description?, kind?, scope?, reach?, target?}`, where `op` is `add`,
  `revise`, `delete` or `dead`.
- `remind_feedback`: `{id, label, disposition?}`, or a list of those when several reminders fired on
  one turn.

`engine/actions/fieldshapes.py` puts a shape a run evidently meant into the canonical one before the
validator reads it. A `remind` with neither `op` nor `id` is an add. One label written as a
one-element list, as `{<id>: <label>}` or under a neighbouring key such as `verdict` or `outcome` is
the `{id, label}` object.

One turn, in order:

1. The model emits an action.
2. Its canonical string is tested against the live set. A match holds the action, counts a fire on
   every matching reminder, and returns the hold in place of the result.
3. The two fields are applied. That comes after the check, so a reminder written this turn cannot
   hold the action it rode on. A note naming what happened (`[REMINDERS: added rem-…]`) rides the
   observation.

A `finish` is never held. Its side fields are still applied, because the last turn is often the one
that carries an outstanding label. If the finish gate sets the finish aside, the model sends it again
with the fields intact, so each field's payload is applied once per guard scope.

## The match target

At the `action` kind everything rests on `canon` in `engine/actions/canon.py`, the one-line
rendering of an action:

```
util:fs-ops mv a b            a util call carries its arguments
script:store stage --note x   so does a call of the routine's own script
shell: rm -rf build/          the command is the action
job:checkpoint survey         a job or goal turn is its verb and the id it acts on
read_file paths=a.md,b.md     the kinds that take a list name it (`view_image` too)
memory_read args=tide,table   a kind identified by another field than its usual one shows that
write_file path=state/x.json  every other kind names its identifying field
memory_write name=n mode=edit a write with several forms says which: replace, create, edit or
                              delete, and for `write_util` also install
children                      a kind with no identifying field is just itself
```

Nothing else is in it: not a file's content, not an edit's anchor. The form is there so that
`^memory_write name=\S+ mode=replace` guards the rewrite of a whole note without holding every edit
or a new note.

The string is not truncated for display, because a shortened target would change what a pattern can
see. There is one implementation, shared by the interceptor and by every surface that shows what
matched, because precision can only be tuned against a stable target.

## The trigger kinds

`kind` says what the pattern is tested against, and it alone decides whether a reminder can hold.

| kind | match target | when | holds |
|---|---|---|---|
| `action` (default) | the canonical action string | before the action is dispatched | yes |
| `result` | the observation as the model reads it | with the observation | no |
| `prose` | the turn's own `say` | with the observation | no |
| `turn:first` | the run's opening turn | with that turn's observation | no |
| `turn:finish` | the finish and its summary | at the finish | no |
| `turn:question` | an `ask_user` turn | with the observation | no |
| `turn:answer` | the turn a person's reply arrived with | with the observation | no |
| `turn:error` | an observation that reports a failure | with the observation | no |

At a `turn:` kind the target opens with the moment's name, so a pattern can anchor on
`^turn:error`.

Everything but `action` describes what has already happened. Those fires cost no turn: they add a
line to the observation. They count a fire and ask for a label like any other.

Each kind is tested at a hook point (`TRIGGER_POINTS` in `engine/assists/points.py`), the table the
[rule assists](rule-assists.md) share. A kind whose point cannot carry its payload fires nothing, and
a pattern that raises did not fire.

The kind is part of a reminder's identity. The duplicate check and the live set compare
`(regex, kind)`, because `^util:fs-ops mv ` on an action warns of a move about to happen and on a
result speaks about one that just did.

A stored record with an unreadable kind reads as `action`, because a store must not fail the run
that loads it. The write gate refuses an unknown kind, because a hook stored under a kind its author
did not mean would never fire and the author would never learn why.

## How often one fires

- **A reminder holds every action its condition matches.** Sending the same held action again is the
  confirmation, and it runs. Once it has run, the reminder is armed again, so a later or a reworded
  action that matches is held. The confirmation always passes, which keeps a stubborn model and the
  gate from locking each other.
- **One hold per action**, however many reminders match. When a reminder, a rule and outside
  content's provenance all match, the first in that order holds. The keys carry their source, so one
  layer never spends another's hold.
- **A compaction re-arms every spent reminder hold** when it elides the middle of the conversation,
  because the caution went with it.
- **The ledger belongs to the guard scope** (`engine/loop/guardscope.py`): a routine's whole run, and
  a conversation's current reply. A resumed leg rebuilds it from the holds in its transcript, so a
  confirmation given before a restart still stands.
- **A held action executed nothing.** It does not count as work behind a finish, and it does not
  spend an allow-once grant, which is spent by use.

The live set is read when the run is built and then kept in step with the run's own ops. It is read
again only when the capability level changes during the run.

## The two stores

They are split by how far a reminder reaches. The question that decides is whether the same
consequence would apply if another routine made this exact call.

| | local | global (curated) |
|---|---|---|
| lives in | `<routine>/state/reminders.json` | `<library>/reminders/<id>.json` |
| reaches | this routine | `universal`: every routine whose action matches. `listed`: the routines whose `shared_reminders` name it |
| written | by the run, without approval | by the curator, each write approved (`remind_confirm`) |
| about | this routine's files, task and state | a util or an action form, or one kind of work |

A curated reminder with no valid reach reaches nobody. `universal` is for a consequence any caller
meets; its anchor limits it, since a routine that never makes the call never pays. `listed` is for a
caution that belongs to one kind of work. A [settings pattern](patterns.md) carries the list for its
kind of work, and each follower's own `shared_reminders` holds it.

The live set is the union of both, with the local one winning on the same `(regex, kind)`.

**Where each part of a local reminder is kept.** Its definition is served from the hook stream,
`.control/hooks.jsonl`, folded by id with the last row winning. Its tally and the run stamp of a mute
are in the routine's store. Editing `state/reminders.json` by hand therefore changes no pattern. Every
write goes to both, and a definition the stream holds and the store does not gets a row there before
the run starts.

**The tally is always the routine's own**, for a curated reminder too, where it sits under
`global_stats`. Whether a fire was useless here is a question about one routine's work, and the
library would otherwise take a commit on every fire.

### Reading the tallies

A routine's development view (`#/changes/<slug>`) shows one row per reminder in force with its
tally, and one per rule assist that has fired. A reminder id printed elsewhere in the console links to
its row. A local reminder has a delete button there. That is the person's one lever over a caution a
run wrote without approval; it is refused while a run is active, because the run would write the row
back. A curated one is removed on the Library tab, which lists every record in the store, including one
the engine skips.

In the transcript, a reminder or a label is drawn on the turn that wrote it.

### What ships

The library seed carries eight curated reminders, all `universal`, each about an action form or a
seeded util that surprises any caller:

| reminder | holds | because |
|---|---|---|
| `rem-shell-holds-no-secret` | a shell command that calls a util which needs a credential | a shell command is handed none |
| `rem-wait-for-one-child` | a `wait` for one child run | the engine announces its exit anyway |
| `rem-pgrep-is-missing` | a shell command that uses `pgrep` | the container image has none, so a guard built on it always starts a second worker |
| `rem-pytest-selection-in-a-pipe` | a pytest selection of three or more files with something after them | one wrong path collects nothing, and a pipe hides the exit code |
| `rem-git-sync-commits-everything` | a git sync with no message | it commits everything dirty under one word |
| `rem-git-stash-is-shared` | a stash pop or apply that names no entry | all worktrees share one stack |
| `rem-backtick-in-a-commit-message` | a backtick in a double-quoted commit message | the shell runs it |
| `rem-memory-write-replaces-the-note` | a `memory_write` that replaces a whole note | the old text is gone |

They are in force from the first run in every routine whose `reminders` dial is not `none`, which is
the default. Nothing asks first: a fresh install has no curator yet. A daemon start installs them only
into a store that holds no curated reminder (`library/seed_sync.py`), so a store in use changes only
through `remind_confirm` and the Library tab, and one you removed does not come back.

### Curation: how a caution becomes shared

Reminders are born local and shared once earned. A bad local reminder taxes one routine's turns, a
bad curated one taxes every routine it reaches. Curating is the work of the routine whose dial is
`reminders: global`. What it finds decides where a caution goes:

| what the evidence shows | goes to |
|---|---|
| a defect or a trap in one util | a report to whoever keeps the util library; the reminders stay local until it is fixed |
| the engine or an API misbehaving | a report to whoever keeps the engine |
| a principle of conduct rather than a call | a general rule |
| a surprising behaviour that follows for any caller | a curated reminder, reach `universal` |
| a caution for one kind of work | a curated reminder, reach `listed`, and the patterns that should list it |
| a pattern that no longer earns its fires | `op: dead` on the row |

Promotion is an `add` at global scope with a reach, then a `delete` of each local copy. The tally
starts fresh, because it is evidence about one routine. A `revise` cannot move a reminder between
scopes.

## Setting a hook on another routine

`remind {op: add, target: <slug>}` writes the hook into that routine's local store. Nothing is
started and nobody is interrupted: the target meets it on its next run, as it does a
[report](messages.md).

| decision | who makes it |
|---|---|
| that the hook exists | the routine that set it, once |
| whether it stays | the target, on any fire |
| revising its wording | the target only |

A foreign hook's fire says who set it. The answer rides `remind_feedback` as `disposition`:

- **`keep`** leaves it live. Omitting the field changes nothing.
- **`mute`** silences it for the rest of this run. The record is stamped with the run
  (`muted_run`), and the mute has expired in any other run, so a run that dies cannot leave a hook
  silenced for good.
- **`remove`** deletes it and remembers the refusal, so the same routine cannot set that pattern for
  that kind again.

The write is refused when the target already holds its cap of local reminders, already holds that
`(regex, kind)`, or removed the hook before. A child run cannot set one, since it would bind a run
nobody in its tree supervises.

## Retiring a row in another routine's store

`remind {op: dead, target: <slug>, id: rem-…, description: <the reason>}` marks one row dead. The
row stays with its whole tally and stops firing. The annotation is a sidecar in the holder's store:

```json
{"reminders": [{"id": "rem-<run-ts>-1", "stats": {"fires": 22, "could_not": 8}}],
 "dead": {"rem-<run-ts>-1": {"by": "<routine>", "at": "<time>", "reason": "<why>"}}}
```

- **Why annotate.** Deleting the row destroys the tally that shows the pattern was too broad.
  `op: delete` with a `target` is for a row with no evidence worth keeping.
- **What it needs.** The `reminders: global` dial, the same grant as writing the curated store. A
  child run is refused.
- **Whether the holder is enabled is not asked.** A disabled routine never reads the report that
  would otherwise ask it.

## The outcome label

Every fire is counted (`fires`), and the model labels how it turned out:

| label | meaning | reading |
|---|---|---|
| `could_not` | the consequence was impossible for this action | false positive: narrow the pattern |
| `would_have` | it was on track and the hold avoided it | the reminder's value |
| `did` | the run went ahead and it happened | the caution is not landing |
| `didnt` | the run went ahead and nothing bad happened | benign, or a soft false positive |

`fires` minus the labels is the number nobody labelled.

- **A label answers one fire, once.** The engine counts the fires still owed a label and refuses a
  label with none behind it, since otherwise one reminder could collect any number of them.
- **Labelling is not enforced.** Refusing an action over bookkeeping would put the layer in the way
  of the work. The engine asks once more, two turns after the fire, because `did` and `didnt` are
  known only after the action ran.
- **The tally decides nothing.** After five fires (`PRUNE_MIN_FIRES`) with `could_not` ahead of every
  other label (`looks_too_broad`), the hold shows the run that record and suggests revising or
  deleting the pattern. Nothing is retired automatically.

`record` in `reminders/store.py` is the only writer of a tally and works from disk. When the run
rewrites its store, definitions come from memory and tallies from disk, because either source alone
would lose the other's changes.

## Replaying a pattern over past runs

```sh
uv run rsched gate-replay <routine> --runs 20
uv run rsched gate-replay <routine> --regex 'action=^util:git push'
```

This replays the routine's live set, or a candidate pattern nobody has adopted, over its newest
archived runs (20 by default, `0` for all). Per reminder it reports how often it would have fired and
held, including a pattern that fires nowhere. The same command judges the stages' declared `outputs:`
checks and the [rule assists](rule-assists.md).

`readmodels/gatereplay.py` is pure: parsed events in, a report out. It uses the engine's own
rendering and matching, since a second implementation would drift from the live one. A `state` or
`script` exit check reads the filesystem as it is now, which says nothing about the archived run, so
it comes back `unknown`.

## The capability

```yaml
capabilities:
  reminders: none | local | global
  remind_confirm: always | creations | never
```

| `reminders` | what it allows |
|---|---|
| `none` | the layer is off and both side fields are removed from the action schema |
| `local` | the routine's own and the curated reminders that reach it apply, and the run writes its own |
| `global` | the run also writes the curated store and may retire rows in other routines' stores |

Both are settings a person makes per routine; no permission document stands behind them. A new
routine starts with `local`: a caution a run leaves itself about its own actions is ordinary conduct.

`remind_confirm` says who approves a curated write. `creations` asks only for a new one. It is its own
dial because a curated reminder interrupts routines that never asked for it. A child run cannot touch
the curated store.

A reply to that approval that decides nothing reaches the run as the note on its action, with the
request to send the same op again. Nothing reaches the store on it, and a finish that carried the op is
set aside so the run does not end over the person's question.

A denied scope can be requested: `reminders:local` and `reminders:global` are
[access-request](rules-permissions.md) entities.

## What a run may store

Checked before the action becomes a turn, so a malformed op is corrected rather than dropped:

- The pattern compiles, is at most 200 characters (`MAX_REGEX_CHARS`), and does not match the empty
  string, which would hold every action.
- An `action` pattern anchored with `^` opens the way some action renders. One that opens
  `^script name=` can never fire, and the refusal names the form that exists.
- The caution is not empty.
- A curated `add` names its reach, and a local op has none.

Reported back as a note on the observation, because they need the live store:

- **The caution is cut to 400 characters** (`MAX_DESCRIPTION_CHARS`), and the note quotes what was
  cut. The action is not refused, since that would charge the turn the field exists to spare.
- **At most 40 local reminders** (`MAX_LOCAL`). Every live reminder is tested against every action.
- **A duplicate `(regex, kind)` in the same store is refused.** Across stores it is allowed: a local
  one shadowing a curated one is the intended precedence, and promotion passes through that overlap.
- **A revise or delete of a curated reminder asks the dial about the reminder's own scope**, not the
  one the op names. A `listed` reminder this routine does not list is found only when the op says
  `scope: global`.

Two bounds hold whenever a reminder arrived. A match reads at most 2,000 characters of the target
(`MATCH_TARGET_CHARS`) and may take at most 50 ms (`MATCH_TIMEOUT_S`), because a pattern that
backtracks would stall every action. That is processor time, so a busy box shortens nothing: an ordinary
pattern needs well under one. A match cut off counts as not firing and the action runs, because a reminder is
advice and no permission: holding instead would stop every action over one bad pattern. An id that is not a plain
`rem-…` id is refused wherever it would become a filename, because the library is written by several
parties. The library linter applies the same checks to what is already in the curated store.

## A reminder is one configuration of a hook

`hooks/model.py` describes a hook by five fields: trigger, addressee, payload, delivery and
disposition. A reminder, a report and a message sent into a live run are three settings of them. A
reminder's delivery is `hold_before_action` at the `action` kind and `turn_boundary` at every other.
Holding is the only delivery that can change what runs.

Among the places a lesson can be kept, a `note` is this run's, a reminder is the routine's and fires
at a moment, a memory note is recalled by the routine, and a rule binds every routine that holds it.
