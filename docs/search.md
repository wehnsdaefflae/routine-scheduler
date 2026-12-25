# Instance-wide search

The search box in the app header answers "which run mentioned X?" and "what did I decide
about Y last month?" across the WHOLE instance — every routine and every conversation —
without opening runs one by one. Press `/` (or `Ctrl-K`) anywhere in the console, type,
and hits drop down grouped by routine/conversation; each one deep-links into the run,
conversation, decisions, or routine view it came from.

## What is searchable

Model-authored and user-authored **prose**, never raw tool output:

- **Run transcripts** (both homes, gzipped archives and subrun trees included): the
  model's `say` narration and `note` lines, finish summaries, questions and answers,
  and your injected messages.
- **result.md** finish reports and the navigable `history/` archives compaction writes.
- **LEDGER.md** per routine with its engine-rotated **`.ledger/`** months, and **`.memory/`** notes.
- **Durable decision records** (`questions/pending/` — asks and util approvals).
- **Recipe files**: `main.md`, `stages/`, and `instruction.md`.

Deliberately NOT indexed: `routine.yaml` / `tuning.yaml` / server config, `state/`,
`inbox/`, artifacts and attachments, the engine's `.util_outputs/` and `.doc_cache/` stores
(spilled util output, documents read_file converted — bulk copies of what a run read), and
anything under `background_home` (transient by
design — a detached task's results land in its owner conversation's transcript). Tool
observations are excluded on purpose: they carry file contents wholesale — bulky,
derivative, and where a leaked secret would live.

## Query syntax

Plain words are ANDed, and English inflections fold together (porter stemming:
`playbook` finds `playbooks`; words it doesn't recognize match their exact form). FTS5
syntax passes through when it parses — `"exact phrase"`, `telem*` prefix matching,
`zebra OR okapi`, `NEAR(a b)`. Anything the FTS5 parser rejects (hyphens, stray quotes)
is retried with every term escaped as a plain phrase, so everyday queries never see a
syntax error.

## How the index works

An SQLite **FTS5** database (stdlib `sqlite3`) at
`<routines_home>/.control/search.sqlite3` — a **pure cache**: delete the file and it
rebuilds from disk; the flat files stay the only source of truth (the no-database
philosophy of `registry.py`). A CORRUPT file heals the same way wherever it is met: a
refresh or a query that finds it malformed throws it away and the pass rebuilds from disk
(a lock or busy timeout is transient and never discards it). The daemon/web process is its
ONLY writer — engine subprocesses never touch it.

Freshness is per-file stat fingerprints (inode + mtime + size, the registry's model):
each refresh re-stats the sources, reindexes what changed (newest runs first), and
prunes rows for files gone from disk — run retention and routine deletion clean the
index automatically.

Inside a file it is incremental as well. A run's transcript GROWS all day, and re-extracting
the whole file on every pass meant deleting and re-inserting every one of its docs each
minute (~68 ms for a 2.1 MB transcript of 597 docs, against ~0.6 ms to append). So a plain
transcript that only grew — same inode, larger — is indexed **append-only** from the byte
offset already indexed: only the events after it are read and inserted. A partial final line
is held back by the reader and its offset stops before it, so a half-written event is indexed
exactly once, on the pass after it is complete. Everything else falls back to the whole-file
path unchanged: a shrunk or truncated file, a new inode (an atomic rewrite), a rotated
`.gz` (whose stat size is compressed bytes), any other source kind, and any file with no
offset recorded yet. Because the index is a pure cache, a schema change needs no migration
either: the version mismatch throws the file away and the next pass rebuilds it from disk.

Two triggers keep it warm:

- a **maintainer task** in the daemon (`rsched/readmodels/search/maintainer.py`) runs a
  bounded refresh pass in a worker thread (back-to-back while a backlog remains, then once a
  minute; a long pass commits every 50 files, so readers see its progress as it goes), and
- every **query** tops up freshness with a ~2s budget first, so results never show a
  deleted run and always include the latest finished one — unless the maintainer is
  mid-pass, in which case the query does not queue behind it (a pass may hold the writer for
  15 s): it reads the index as it stands and answers `index.refreshing: true`.

**And there is deliberately no THIRD trigger at run end.** The design asked for one — *"index a
run's transcript when it finishes"* — and that was measured and decided against rather than left
open. The maintainer already reaches a finished transcript within a minute, a query tops the index
up before reading it, and the append-only path cut the work the trigger would have hastened from
~68 ms to ~0.6 ms. Against that, an engine-side trigger would make a SECOND writer of a cache
whose one-writer rule is the paragraph above: the gain is a fraction of a second inside a
one-minute window, and the cost is the invariant. If a future change makes a finished transcript
expensive to index again, this is the trade to re-measure first.

`GET /api/search?q=…&limit=…` (bearer-authed like every route) returns ranked hits
with snippets and enough metadata (home, slug, run ts, subrun path, event kind, turn,
phase) to group and deep-link. Malformed queries come back as a 400, never a 500; an index
that is busy (a lock or busy timeout) is a 503 to retry, never a complaint about the query.
