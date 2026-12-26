# Revise recipe

A routine's **recipe** is `main.md`, its `stages/` modules and `tuning.yaml`: what the routine does,
in what order, how it words things and how much it deliberates. An ordinary run cannot edit its own.
Revising a recipe unlocks it for one leg of one run, so the run that saw what went wrong makes the
change.

There are three ways in:

| who asks | where | who edits |
|---|---|---|
| you | the message box of a finished run | that run, resumed as a full leg |
| the run itself, at its finish | a card on the **Decisions** page | that run, resumed as a narrow leg |
| another routine | a card on the **Decisions** page | the target routine's next ordinary run |

A change takes effect on the routine's next run. A conversation has no revise mode: its recipe is
the shared `converse` workflow.

## Asking for a change yourself

On a finished routine run's page, tick **editable recipe** beside the message box, type the change
and send:

- *"make the report shorter — three bullets, no preamble"*
- *"stop re-checking sources you already verified this run"*
- *"add a step that emails me the summary at the end"*

**Change through Revise recipe** on the routine's page opens its last finished run with the box
already ticked.

The run resumes with its whole transcript, so it knows what happened. It edits its recipe files with
`read_file`, `edit_file` and `write_file`, says what it changed in its finish summary, and the engine
commits the change. This leg is a full one: what you type may ask for more than an edit.

## When the run proposes it first

Every finishing routine run owes a verdict on its own recipe, and the changes it names become one
**recipe revision** card on the Decisions page, in the run's words, at most eight lines
(`src/rsched/engine/finish/recipeproposal.py`). A run that already holds `recipe-authoring` edits
its recipe directly instead.

The card offers three answers:

- **apply it** resumes that run with its recipe writable, to make the edit it proposed.
- **edit** lets you reword the lines first; **apply edited** sends yours. The proposal is prose, not a
  patch, so its wording is what the resumed run is told to do. The run is told that the words are
  yours, so it implements your version rather than restoring its own.
- **discard** asks why: the change is not wanted, or you have made it yourself. The routine is told
  which, and its next run reasons from it, so the answer has to be the true one.

**The card can refuse.** Applying is withheld while the run is live or its process is still ending,
and the card says it unlocks when the run finishes. If retention has pruned the run, there is no leg
to resume: change the recipe in the routine's own editor and discard the card.

**The card is not spent by the click.** It stays until the leg reports a finish it authored itself. A
leg that dies earlier leaves the approval and its lines standing, your edited wording included, and
the run's result says so. One approval can arm three legs (`MAX_ARMS` in
`src/rsched/runs/revise.py`); a leg that never took a turn is not counted. Past the limit the card
sends you to the recipe editor, because something is failing before the leg can work.

### The narrow leg

You approved an edit, not a second run of the task, so the engine shapes the leg to be only that
(`src/rsched/engine/finish/reviseleg.py`):

- **Actions.** `read_file`, `edit_file`, `write_file`, `finish`, `report` and the always-available
  `list_models`. No shell, utils, scripts, memory, jobs or child runs.
- **Orientation.** The leg cannot search, so its opening note carries an index of the files it may
  edit: every heading of `main.md` and `stages/*.md` with its line number, and the length of
  `tuning.yaml`. Headings inside code fences are left out. Past 90 headings the index says how many
  were cut.
- **Budget.** A backstop of 12 turns, or the routine's own `max_turns` if that is smaller. The
  reserved finish turn applies as usual.
- **Finish.** It owes no accounting for the task, no job checkpoint and no recipe verdict, and no
  rule assist fires: the proposing leg already answered for the run.
- **Waiting answers.** Answers in the routine's inbox are named to the leg but not consumed. It could
  not act on them, and marking them read would lose them for the next run.
- **Record.** The run keeps the status its proposing leg recorded. The leg's summary is appended to
  `result.md` as `**Recipe revision leg** (<status>): …`, and its spend is added to the run's usage in
  a row marked `leg: "revise"`.

## When another routine proposes the revision

A routine that holds **recipe-authoring** can propose a revision to a different routine's recipe:
`create_routine` with `revises: true` and the target's slug, its `prompt` carrying one change per
line, at most eight (`src/rsched/engine/actions/create_routine/revise.py`). It suits a routine whose
job is to watch how others run. A child run cannot propose one, and a routine cannot aim it at itself.

You approve it, always: the proposal is one card, and nothing reaches the recipe before you approve.

The edit is then made by a run of the routine that owns the recipe, never by the proposer. The lines
wait as an invitation (`src/rsched/messages/recipe_invitations.py`, at most eight per routine), and
the target's next run boots with its recipe unlocked and the lines in its inbox, told whose they are.
It may refuse a line that is wrong about what its runs do, and says so in its summary. This is a full
run: it does the routine's task as well, so it keeps its tools, its budget and its accounting.

## What a revision cannot change

`routine.yaml` — schedule, budgets, models, permissions, filesystem roots — stays sealed on every leg.
If a request needs a config change, the run files it as a decision carrying the exact change, and
**approve & apply** on the Decisions page applies it. You can also change it on the routine's page.

## How the unlock works

The web route drops a marker, `revise.json`, in the finished run's directory before it resumes the
run (`src/rsched/runs/revise.py`). The loop reads it once at the start and clears it, so the unlock
covers that leg alone and no grant is stored. The card's marker carries `leg: "edit"`, which makes its
leg narrow. If the resume is refused, the marker is taken back, so no later leg inherits an unlock
nobody approved for it.
