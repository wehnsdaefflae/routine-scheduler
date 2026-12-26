# Rule assists: surfacing a curated rule at the moment it applies

A general rule is prose the model has to notice the moment for. The realistic failure is a run
that means to follow a rule and forgets it when it applies, rather than one that refuses it.

An **assist** does the noticing. It is a `(moment, predicate) → line` declaration in a rule's own
frontmatter: a deterministic check over the situation that surfaces the rule's operative line when
the rule becomes relevant. [Consequence reminders](reminders.md) are the same kind of trigger with
a different author: a run learns a reminder from its own surprise, the library states an assist
deliberately.

| what | where |
|---|---|
| the declaration, its validation, the moments and payloads | `library/assists.py` |
| what a rule may have the engine perform | `library/performable.py` |
| the checks | `engine/assists/predicates.py` (`engine/assists/notebook.py` for the notebook one) |
| which moment exists and what it may do | `engine/assists/points.py` |
| firing, delivery and the once-only guards | `engine/assists/assist.py`, `engine/assists/state.py` |
| the daemon's exit | `engine/assists/restart_hook.py` |
| performing an action | `engine/actions/perform.py`, worded by `engine/observations/performed.py` |
| outcome labels and the tally | `engine/assists/holdlabels.py`, `reminders/assist_stats.py` |

## Why timing and not enforcement

A mechanical check is a function of the trace a run leaves behind. It can separate compliance from
violation only when the two leave different traces, and for most rules they do not. Take
`fix-the-cause`: two runs face the same failing test, one removes the cause and the other patches
the symptom. Both leave a diff that turns the check green and a plausible summary. Which one it was
is a fact about inputs the code has not met yet, so no predicate over the trace can tell.

Relevance is different: it is a property of the situation, and the situation is in the trace. The
rule nobody can check can still be timed. An assist therefore never grades a run. It detects the
moment and puts the line there.

Two limits follow. A line fired at the wrong moment is worse than none, because a run trusts a
fired assist to be relevant, so a predicate prefers to miss rather than to guess. And the line is
authored as its own field, never cut from the body, because a rule full of caveats is exactly the
one an excerpt would misrepresent. The rule keeps its rationale and caveats; the surfaced line
always names the way to them (`read_rule`).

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

| field | contract |
|---|---|
| `id` | short kebab-case, unique within the rule; `<rule>/<id>` is the assist's key |
| `moment` | one of the eight below |
| `predicate` | a name the engine implements, whose moment is this one |
| `payload` | `remind`, `note`, `hold` or `action`, as the moment allows; `remind` when omitted |
| `perform` | the action to perform; required with `action` and refused with any other payload |
| `line` | the operative instruction, at most 500 characters |

The block is called `assists:` because `routine.yaml` already has a `triggers:` key, for the events
that start a run (`scheduling/triggers.py`).

A rule names a check and never ships one: a rule is prose in a git-synced directory with several
writers, and must not be able to ship code. The registry is `PREDICATE_MOMENTS`, so a predicate the
engine no longer has is a lint error rather than a dead assist.

`lint_rule_text` validates the block, which covers every authoring surface: the `write_rule` action
(before its approval ask), the Library tab's save, `rsched lint`, and the per-rule `problems` the
Library page shows. At run time an invalid entry is dropped and the rest of the rule still works.

## The eight moments

| moment | fires | delivery | payload | cost |
|---|---|---|---|---|
| `pre-action` | on the action about to run | the action is held | `hold` | one turn |
| `observation` | on the observation that just came back | a tail on that observation | `remind`, `action` | none |
| `boundary` | at a turn boundary | an appended `ENGINE NOTE` | `remind`, `action` | none |
| `spawn` | on a child run just started | an appended `ENGINE NOTE` | `remind` | none |
| `child-exit` | on a child run's hand-back | an appended `ENGINE NOTE` | `remind` | none |
| `pre-finish` | as the run tries to end | the finish is deferred | `remind` | one turn |
| `run-end` | once the run's result is written | a line in `state/notes.md`, for the next run | `note` | none |
| `restart` | as the daemon exits under a live run | a line in `state/notes.md`, for the next leg | `note` | none |

The moment and the payload are coupled, and the linter enforces it. A chosen action can only be
reached by stopping it, so `pre-action` can only hold. A moment with no action in hand has nothing
to stop. At `run-end` and `restart` no model is left to remind. Only `observation` and `boundary`
may have the engine perform an action, because there the run goes on and a turn follows to read the
result.

- **`observation`, `boundary`, `spawn` and `child-exit`** are free because they append to a message
  the run was getting anyway, or add one at the turn boundary (`enginenote.append`, which writes
  the live message and the transcript record from the same string). They only append: the composed
  prompt is a caching contract.
- **`spawn` and `child-exit`** fire where the engine delivers the child's row to its parent
  (`announce_started_children` and `announce_finished_children` in `engine/loop/feeds.py`), after the
  row, so the line comments on something the model can see. A running child cannot be re-briefed,
  only killed and started again, so `spawn` is the last moment a thin brief is cheap to fix.
- **`pre-finish`** costs a turn because a line surfaced as the run ends is one nobody can act on.
  It is one rung of the finish gate (`engine/finish/rungs.py`). It is never asked of a child run, on
  the reserved finish turn, or on a narrow revise leg, and at most one finish is deferred across
  all assists.
- **`run-end`** fires in `engine/finish/closeout.py`, after `result.md` and before the autocommit,
  so the note is committed with the run that learned it. The next run's state digest carries the
  tail of `state/notes.md`.
- **`restart`** is fired from outside the run, by the daemon that is exiting
  (`at_daemon_exit`), over the runs the runner still holds. It is best-effort: it may never delay
  or fail the shutdown.

In the console, a row whose observation names a fired assist carries a strip outside its fold
(`ruleFireStrip` in `static/components/transcript/concept-rows.js`), with the rule linked to its
prose. The strip says whether the action was held. It reads the structured `assists` field only,
because matching rule names in prose would link ordinary words.

### An action the engine performs

An assist whose payload is `action` has the engine do one thing itself, and the run reads the result
on its next turn:

```yaml
assists:
  - id: look-at-the-check
    moment: observation
    predicate: repeated-failure
    payload: action
    line: The same call has failed twice. This is what the check says about it.
    perform:
      kind: script
      name: check
      args: ["--brief"]
```

It suits a step that needs no judgment: the same action with the same arguments every time the
moment comes. `line` stays required, because it tells the model why the result is there.

| `kind` | fields | what it does |
|---|---|---|
| `read_rule` | `name` | brings a rule's full text |
| `read_file` | `path`, `start_line`, `max_lines` | reads one file |
| `script` | `name`, `args`, `timeout_s` | runs the routine's own script |
| `util` | `name`, `args`, `timeout_s` | runs a library util |

Every other kind is refused with its reason, both when the rule is written and at the moment. The
two lists (`PERFORMABLE` and `NEVER`) together cover every action kind, so a new kind has to be
decided about. Writing, deleting, asking, reporting, starting child runs and finishing stay the
run's own.

**It can do no more than the routine, and in places less.** The action passes the routine's
permissions, its file roots and the sandbox like one the model sent. It is not performed at all when:

- it could reach a person or a machine: a verb such as `send`, a util a permission document reserves
  or one that calls it, a script that reaches the network, or a command for a remote machine;
- a gate would put it to a person: a secret nobody has decided about, or a check of commands on a
  machine where the run is root;
- the run holds a permission given for one use, which the action could spend;
- a person has just stopped a call of the same turn;
- only the reserved finish turn is left.

None of these asks anybody anything. The run reads that the action was not performed, and why.

**When it runs.** The assist fires at its moment, and its action waits for the next turn boundary,
after every action of the reply in hand. So it stops no chain, and no action of the run's is decided
in ignorance of it. At most two are performed at one boundary and six in a guard scope; an assist
that meets the limit has not fired and may fire later. The performed action fires no assist, no
reminder and no hold, so one can never set off another.

**What it counts as.** It costs no turn, and its failure neither ends the run nor counts as the
run's. It does not let a run finish that has done nothing itself. In the overhead measure it is
by-rule work and enters no share. Its observation event has no turn number and carries `hook_action`
with the assist, the action and the line, so a resumed leg shows the model the same words and
performs nothing again. The console shows it as a row of its own, naming the rule.

**Who can write one.** The operator, in the Library tab. A run with the `rule-authoring` permission
may propose one through `write_rule`, and that always waits for the operator's approval, whatever
`rule_confirm` says: the question names every action in full. A run that holds a write grant on the
library folder itself is past that question, as it is for the code of a util, so grant that folder
with this in mind. No seed rule performs an action.

### The shared hold seam

`pre-action` uses the same interception as the reminders, `engine/loop/hold.py`. Two things would
go wrong if each layer owned one:

- **The ledger key.** Re-emitting a held action is the confirmation to proceed, so a hold has to be
  remembered. The key carries the source, or one layer's hold on an action string would silently
  spend another's.
- **One interruption per action.** However many sources match, the model is stopped once. The order
  is reminder, rule, provenance: the specific before the general.

The third source is **provenance** (`engine/reminders/provenance.py`). Once a util whose header
declares `ingests:` has brought outside content into the run, the first outbound action is held
once per guard scope, naming where the content came from. Outbound means a verb `send`, `post` or
`push`, a util or verb a permission document reserves, or a `shell` command. A util reserved as a whole that
itself declares `ingests:`, such as a browser, is a source and not outbound. It is tallied under
`provenance/outbound`, beside the assists.

A held action has not run, so it grounds no finish and spends no allow-once grant
(`transcript.is_hold`).

## Guards

- **An assist fires at most once per guard scope.** A trigger that can fire twice on one situation
  livelocks a stubborn model into a dead budget. The scope is a routine's whole run, every leg of
  it, and a conversation's current reply (`engine/loop/guardscope.py`).
- **A resumed leg rebuilds its guards from the transcript.** Every event that carries an assist's
  line names it (`assists`), and a pre-finish deferral is also marked `assist`. Without that a
  restart would let every assist fire again.
- **A predicate that raises did not fire.** A library document names the check, and the run's work
  is not this layer's to lose.
- **Nothing reaches a routine that does not hold the rule.** Holding the rule is the person's
  decision that the routine practises it; an assist changes only when its line is read, never what
  the routine may do. A rule bound to a live run brings its assists, and one unbound takes them
  away (`rules_bound` and `rules_unbound`, called from `engine/loop/switches.py`).

## The thirteen predicates and the rules that use them

| predicate | moment | declared by | fires when |
|---|---|---|---|
| `uncheckpointed-repo-write` | pre-action | `git-checkpoint` | a `write_file` or `edit_file` lands in a git repo outside the routine's own directory whose working tree holds changes no commit can restore |
| `repeated-failure` | observation | `fix-the-cause` | the same call has now failed twice |
| `capability-denied` | observation | `ask-policy` | a permission refused something and the run is not already requesting it |
| `user-corrected` | boundary | `fix-the-cause` | the person wrote something since the last boundary |
| `asks-piling-up` | boundary | `ask-policy` | three or more deferred questions are open |
| `outcome-questioned` | boundary | `outcome-first` | the person's words question what the routine produces |
| `thin-child-brief` | spawn | `evidence-discipline` | a child's brief is under 400 characters or names nothing it can open |
| `child-fell-short` | child-exit | `evidence-discipline` | a child ended with a status other than `ok` |
| `unclosed-delivered-report` | pre-finish | `problem-routing` | a report handed to this run is still owed an answer |
| `rendered-output-unseen` | pre-finish | `interface-craft` | the run wrote a page, a document or a moving image and never looked at a rendered result |
| `notes-outgrew-memory` | pre-finish | `decision-record` | 40 or more notes since the last `.memory/` write, or more than 25 notes in its index, and this run wrote no memory note |
| `children-killed-at-end` | run-end | `evidence-discipline` | children were still working when the run finished |
| `work-cut-by-daemon-exit` | restart | `evidence-discipline` | the daemon exits while the run is mid-work, not waiting, paused or queued |

Four of the thirteen cost a turn: the one hold and the three at `pre-finish`.

What the table cannot say:

- **`uncheckpointed-repo-write`** treats a tree that is clean at HEAD as an undo point for the rest
  of the run, because HEAD restores what the run found. The repo is remembered
  (`undo_points`) and named on the write's observation (`undo_point`), so neither the run's own
  first edit nor a restart makes it look unsaved. A tree git cannot read counts as unsaved.
- **`repeated-failure`** asks the same function that tallies failures (`failure_tally_key` in
  `engine/observations/outcome.py`). A util or script may declare a documented non-zero exit as
  informational in its docstring header (`informational-exits: 2`). Such an exit is not a failure
  when it is the only thing wrong with the call.
- **`outcome-questioned`** reads each message of the person's once, those delivered at boot
  included, against a plain vocabulary in English and German. It exists because such words are
  easily misread as a correction of how the routine works, which buys more self-checking instead of
  better results.
- **`unclosed-delivered-report`** re-reads the report store at the moment of asking, because a
  thread can be closed in other ways than an answer from this run.

## The tally and the label for a hold

Every fire is counted per assist in `state/assists.json`, in the same fields a reminder's tally
keeps (`STAT_FIELDS` in `reminders/store.py`). `reminders/assist_stats.py` is the file's one
writer. `measures/health_cautions.py` reads it for the console's table.

A fire at a free moment is only counted. A hold spends a turn, so it also asks for one of the four
outcome labels a reminder uses: `could_not`, `would_have`, `did`, `didnt`. The hold's observation
names the key to carry and what the labels mean. The label rides `remind_feedback` on a later
action, and the shape of the id decides where it goes: an assist key always contains `/`, a reminder
id never does. One label answers one hold, once. A routine whose `reminders` dial is `none` has no
`remind_feedback` field, so its holds stay unlabelled.

`fires` minus the labels is the number of holds that bought no evidence, which is what decides
whether a trigger keeps costing a turn.

## Replaying the assists over past runs

```sh
uv run rsched gate-replay <routine> --rule <slug>
```

This replays the assists of the rules the routine holds, plus those of a candidate rule named with
`--rule`, over its archived runs (`readmodels/gatereplay_assists.py`). Each predicate runs its own
code over a situation rebuilt from the transcript, under the live guards. Per assist it reports the
runs it would fire in beside those the record says it did: `gained` is a fire the record lacks,
`lost` a recorded fire the replay cannot reproduce, which is the sign of a regression. An assist that
performs an action is listed with what it would have performed; a replay performs nothing.

A predicate that depends on the world as it stood then is listed as not replayed, with the reason
(`NOT_REPLAYED`). `REPLAYED` and that table together cover the registry. `capability-denied` is
replayed in part (`PARTIAL`): a refusal at the validation seam leaves no transcript event.

## Payloads that do not exist

`remind`, `note`, `hold` and `action` are all a rule can declare. Pre-filling a draft for the model
(`scaffold`) is not built, so it is not in the vocabulary: a value the engine does not honour would
be a false statement in the library's own contract.

## Reaching a live instance

The seed sync only adds files, so on its own it would never carry a new entry into a rule the live
library already has. `sync_seed_rule_assists` in `library/seed_sync.py` does, at every daemon boot
and entry by entry. It inserts the seed entries a live rule is missing, never changes one that is
there, never brings back an id the rule's git history shows somebody removed, and edits nothing but
the `assists:` block. Adding the entry to the seed rule is therefore the whole delivery, with one
exception: an entry that performs an action is never carried into a live rule, because it would act
in every routine already holding it. The health check names the missing entry and the operator adds
it in the Library tab. A seed rule
whose prose must change on a live instance needs a one-shot migration instead.
