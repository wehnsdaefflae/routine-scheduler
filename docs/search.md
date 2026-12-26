# Instance-wide search

The search box in the console header finds text across the whole instance: which run mentioned something, or what
you decided about it. It covers every routine and every conversation. Press `/` or `Ctrl-K` and type. The hits are
grouped by routine or conversation, and each one opens the run, conversation, decision or routine it came from.

## What is searchable

The index holds prose that a model or a person wrote, never tool output:

- **Transcripts** of both homes, child runs and compressed archives included: what the model said, its notes, finish
  summaries, questions, answers, and your messages.
- **Results and archives**: each run's `result.md`, and the `history/` files that compaction writes.
- **A routine's record**: `LEDGER.md`, its archived months, and the notes in `.memory/`.
- **Pending decisions**: the question, its options and its default.
- **Recipes**: `main.md`, `stages/` and `instruction.md`.

Everything else is left out: configuration, `state/`, `inbox/`, artifacts, attachments, spilled util output and
converted documents. A detached background task's own directory is left out as well, because its result arrives in the
conversation that started it. Observations are excluded because they carry whole files, and are where a leaked secret
would be.

## Query syntax

- Several words must all match.
- English endings fold together: `playbook` also finds `playbooks`. Other languages match exact forms.
- `"exact phrase"`, `telem*`, `zebra OR okapi` and `NEAR(a b)` work as in SQLite's FTS5.
- A query that FTS5 cannot parse, such as one with a stray quote, is retried as plain words. You never see a syntax
  error.

The box searches from two characters on.

## The index is a cache

The index is an SQLite FTS5 database at `<routines_home>/.control/search.sqlite3`. The files remain the only truth. A
missing, damaged or outdated database is rebuilt from them, so a schema change needs no migration. A lock is
transient and never discards the index.

**The daemon's process is the only writer.** An engine process never touches the index, so a finished run is not
indexed at the moment it ends. Two things keep the index fresh:

- **The maintainer** (`readmodels/search/maintainer.py`) runs a pass of up to 15 seconds, once a minute, and one second
  apart while a backlog remains.
- **Every query** first spends up to two seconds catching up. If the maintainer is in the middle of a pass, the query
  does not wait: it searches the index as it stands and says `refreshing`.

A pass checks every file's inode, modification time and size. It indexes what changed, newest run first, and drops
what is gone, so retention and deletion clean the index too. A transcript that has only grown is read from where the
last pass stopped (`readmodels/search/incremental.py`). A half-written last line is left for the next pass. Any other
change re-reads the whole file.

## The API

`GET /api/search?q=…&limit=…` returns `hits`, best first, and `index`. The limit is 50 by default and 200 at most.
Each hit has its kind, home, slug, run, child run, turn, phase and time, with a snippet.

| answer | meaning |
|---|---|
| `index.pending` above 0 | files still wait to be checked, so results may be incomplete |
| `index.refreshing` | this query did not catch up first, because a pass was running |
| 400 | the query is empty or has nothing to search for |
| 503 | the index is locked; try again |

The routine token is refused here: a search reads every routine's transcripts, which is wider than any run may read
(`web/auth.ROUTINE_TOKEN_DENIED_READS`).
