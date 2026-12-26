# The Playground

The Playground is an experimental retrieval layer that runs inside a conversation you flag for it.
After a turn, it may add one line to the observation, pointing at a util or a memory note that seems
to fit. It logs every line it added, and every one it withheld, for you to judge.

It has no console page and no API. A flagged conversation is otherwise an ordinary conversation.

## Turning it on

Add the block to that conversation's own `routine.yaml`:

```yaml
playground:
  on: true
  features: [util-hint, memory-hint]
  min_score: 1.1          # optional; the default is 1.4
```

Without the block, with a malformed one or without `on`, the layer adds nothing. An unknown feature is
ignored.

## The experiments

| feature | what it does | query |
|---|---|---|
| `util-hint` | after a `shell`, `script` or `write_util` turn, names a util that may cover what the run did by hand | `A+O` |
| `memory-hint` | names a memory note whose `about` line bears on the situation | `O+R` |
| `intent-field` | asks the run once to end its `say` with an `INTENT:` clause; it retrieves nothing | none |

The letters are the parts of a turn a query is built from: **A** the action, **O** the observation,
**R** the run's reading of it, **I** its intention. `R` and `I` are the same text today, the `say`
field; `intent-field` tests whether a run separates them.

`util-hint` does not query the intention, because a run that rebuilds a util does not intend to. The
evidence is the command it ran.

## Reading the results

Each run writes `playground-firings.jsonl` into its own run directory. A row's `kind` says what
happened:

| kind | meaning |
|---|---|
| `fired` | the line was added; the row has the hit and the runner-up |
| `below_floor` | the best hit scored under the floor and was withheld |
| `standing` | the `intent-field` instruction was given |

A row with an `error` instead means the layer failed on that turn and added nothing.

Read the withheld ones too: they show whether the floor is right. After a hint, the same feature stays
silent for six turns, because the run's attention is shared with warnings and rule assists.

## Scoring, and its known weakness

The score is word overlap: the words the query shares with an item, divided by the square root of the
query's length in words. Common words are left out. The words are chosen as in the engine's
own memory recall, which counts the overlap without dividing. Scoring never waits for a model.

**No single floor separates a true hit from a coincidence.** Paths and shell boilerplate match by
accident, and `email` does not match `mail`. That is why the floor is a setting per conversation and
the layer is not part of production.

What is indexed is an item's **condition**, the text that says when it applies:

| store | indexed text |
|---|---|
| utils | the summary, the `usage:` lines and the tags |
| memory | the note's `about` line in `.memory/INDEX.md` |
| reminders | the `description`, not the `regex` |
| rules | `effect.when` and each assist's `line` |

Only the first two have a feature that queries them. The memory index covers every routine's notes, so
a hint names the owner of a note.

## What it can and cannot affect

- **A production run is unchanged.** The seam in `src/rsched/engine/prompt/tails.py` adds an empty
  string for any run without the block. The block is read directly from the file and is no field of
  the routine configuration.
- **It cannot break a run.** A failure inside the layer is logged and adds nothing.
- **It uses the real engine and the real stores**, read-only, because a judgment made on test data
  would say nothing.

Taking an experiment into production is a code change: move it out of this seam, drop the flag, and
test it.

## Where the code is

`src/rsched/playground/`: `stores.py` reads the conditions, `scoring.py` ranks them, `features.py`
declares the experiments and their settings, and `runtime.py` is the one function the engine calls.
`tests/playground/` holds the tests, first of all that a production run is unchanged.
