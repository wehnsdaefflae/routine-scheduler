"""Which docs does one indexed file ALREADY have, and what is new — the write side of the
index, kept apart from the connection, the schema and the query
(`src/rsched/readmodels/search/index.py`).

`refresh()` is already incremental per FILE: it stats every source and reindexes only what
its `(inode, mtime_ns, size)` fingerprint says moved. Measured against the live homes, that
walk is NOT the waste — 66 ms to stat 7,090 indexed files, 190 ms to walk 5,892 sources. The
waste is WITHIN one file: a LIVE run's transcript grows all day, and the whole-file path
`DELETE FROM docs WHERE file_id=?` then re-extracts and re-inserts EVERY doc on every
maintainer pass (one a minute). On a 2.1 MB transcript with 597 docs that is ~56 ms per pass
re-writing text that did not change, into an FTS5 index holding 164,178 docs across 7,090
files — 143,667 of them `say` docs from transcripts.

So a transcript that only GREW is indexed APPEND-ONLY: the byte offset already indexed is
kept per file, and only the events after it are extracted and inserted. Everything else falls
back to the whole-file path, unchanged — that fallback is what makes this safe, not an
afterthought:

- a shrunk or truncated file, or one whose stored offset is past its end;
- a new inode — `atomic_write` renames a fresh tmp file into place, so a rewrite is never
  mistaken for growth;
- a retention-gzipped `.gz`, whose stat size is COMPRESSED bytes and so says nothing about an
  UNCOMPRESSED offset (it is a different path with its own row, and an archive never grows);
- any non-transcript kind, and any file with no offset yet (a cold index, a fresh row).

Correctness rests on `read_events`' guarantee (`src/rsched/runs/transcript.py`): a partial
final line is held BACK and the returned offset stops before it, so a half-written event
contributes no doc and does not move the offset — the next pass reads that line whole and
indexes it exactly once. A doc indexed append-only is therefore identical to the same doc
indexed whole; nothing about what is searchable, the `Doc` shape, the ranking or the payload
changes here.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from . import sources

#: The one source kind that is append-only by construction (the engine opens its transcript
#: `"a"` and only ever writes whole lines to it).
TRANSCRIPT_KIND = "transcript"
APPEND, WHOLE = "append", "whole"

_INSERT_DOCS = (
    "INSERT INTO docs(file_id, kind, home, slug, run_ts, sub, turn, phase, ts, text)"
    " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


def fingerprint(path: Path) -> str:
    """(inode, mtime_ns, size) as one comparable string — atomic_write renames a fresh
    tmp file into place (new inode), so every cross-process rewrite is caught even
    inside one mtime tick. "" = the file vanished between listing and stat.
    """
    try:
        st = path.stat()
    except OSError:
        return ""
    return f"{st.st_ino}:{st.st_mtime_ns}:{st.st_size}"


def _inode_and_size(fp: str) -> tuple[str, int] | None:
    """The inode and size a fingerprint carries, or None when it is empty or unparseable —
    an unreadable fingerprint is never a licence to append.
    """
    parts = fp.split(":")
    if len(parts) != 3:
        return None
    try:
        return parts[0], int(parts[2])
    except ValueError:
        return None


def appendable(kind: str, path: Path, known_fp: str, known_offset: int, now_fp: str) -> bool:
    """True only for a transcript that is the SAME file as the one already indexed and has
    purely GROWN past the offset we stopped at. Every other answer is the whole-file path.
    """
    if kind != TRANSCRIPT_KIND or path.suffix == ".gz" or known_offset <= 0:
        return False
    old, new = _inode_and_size(known_fp), _inode_and_size(now_fp)
    if old is None or new is None:
        return False
    if old[0] != new[0]:        # a new inode is a different file, however alike it looks
        return False
    return new[1] > old[1] and known_offset <= new[1]


def _docs_and_offset(src: sources.SourceFile, offset: int) -> tuple[list[sources.Doc], int]:
    """One file's docs from `offset` on, plus the offset reached. Only a plain transcript
    carries a meaningful offset; every other source is read whole and keeps offset 0.
    """
    if src.kind == TRANSCRIPT_KIND and src.path.suffix != ".gz":
        return sources.transcript_docs(src.path, offset)
    return sources.extract(src), 0


def _insert(db: sqlite3.Connection, file_id: int, src: sources.SourceFile,
            docs: list[sources.Doc]) -> None:
    db.executemany(_INSERT_DOCS,
                   [(file_id, d.kind, src.home, src.slug, src.run_ts, src.sub, d.turn, d.phase,
                     d.ts, d.text) for d in docs])


def index_source(db: sqlite3.Connection, src: sources.SourceFile) -> str:
    """Bring one source file's rows up to date; returns which path was taken (APPEND/WHOLE).

    stat BEFORE read: a file changing during or after extraction keeps a pre-change
    fingerprint, so the very next refresh sees the mismatch and continues it. The OFFSET is
    the authority on what is already indexed — the fingerprint only says whether to look —
    so a transcript that grew mid-read simply resumes from where this pass stopped.
    """
    fp = fingerprint(src.path)
    path = str(src.path)
    row = db.execute("SELECT id, fingerprint, offset FROM files WHERE path=?", (path,)).fetchone()
    if row is not None and appendable(src.kind, src.path, row[1], row[2], fp):
        docs, offset = sources.transcript_docs(src.path, row[2])
        _insert(db, row[0], src, docs)
        db.execute("UPDATE files SET fingerprint=?, offset=? WHERE id=?", (fp, offset, row[0]))
        return APPEND
    docs, offset = _docs_and_offset(src, 0)
    if row is not None:
        file_id = row[0]
        db.execute("DELETE FROM docs WHERE file_id=?", (file_id,))
        db.execute("UPDATE files SET fingerprint=?, offset=? WHERE id=?", (fp, offset, file_id))
    else:
        cur = db.execute("INSERT INTO files(path, fingerprint, offset) VALUES(?, ?, ?)",
                         (path, fp, offset))
        file_id = int(cur.lastrowid or 0)
    _insert(db, file_id, src, docs)
    return WHOLE
