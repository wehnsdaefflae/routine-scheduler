"""One source file's rows in the index: brought up to date, or dropped.

A transcript that only GREW is appended to from the byte offset already indexed, because a live
run's transcript grows all day and rewriting every row on each pass is the cost that matters.
Anything else is re-extracted whole. Both ways leave the same rows: `read_events` holds a partial
final line back and stops its offset before it, so every event is indexed exactly once.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from . import sources

#: Which way `index_source` took.
APPEND, WHOLE = "append", "whole"


def fingerprint(path: Path) -> str:
    """The file's inode, mtime and size as one comparable string; "" when it is gone. The inode
    is what catches an atomic rewrite inside one mtime tick.
    """
    try:
        st = path.stat()
    except OSError:
        return ""
    return f"{st.st_ino}:{st.st_mtime_ns}:{st.st_size}"


def _inode_and_size(fp: str) -> tuple[str, int] | None:
    """The inode and size a fingerprint carries; None when it is empty or unparseable, which is
    never a licence to append.
    """
    parts = fp.split(":")
    if len(parts) != 3:
        return None
    try:
        return parts[0], int(parts[2])
    except ValueError:
        return None


def _keeps_offset(kind: str, path: Path) -> bool:
    """True for a plain transcript, the one source that is append-only. A rotated `.gz` never
    grows, and its stat size counts compressed bytes, which say nothing about an offset.
    """
    return kind == sources.TRANSCRIPT and path.suffix != ".gz"


def appendable(kind: str, path: Path, known_fp: str, known_offset: int, now_fp: str) -> bool:
    """True only for a transcript that is the SAME file as the one already indexed and has purely
    grown past the offset indexed so far.
    """
    if not _keeps_offset(kind, path) or known_offset <= 0:
        return False
    old, new = _inode_and_size(known_fp), _inode_and_size(now_fp)
    if old is None or new is None:
        return False
    if old[0] != new[0]:        # a new inode is a different file, however alike it looks
        return False
    return new[1] > old[1] and known_offset <= new[1]


def index_source(db: sqlite3.Connection, src: sources.SourceFile) -> str:
    """Bring one source file's rows up to date; returns the way taken (APPEND or WHOLE).

    Stat BEFORE read: a file that changes during extraction keeps its older fingerprint, so the
    next pass looks again. The offset, not the fingerprint, is the authority on what is indexed.
    """
    fp = fingerprint(src.path)
    row = db.execute("SELECT id, fingerprint, offset FROM files WHERE path=?",
                     (str(src.path),)).fetchone()
    if row is not None and appendable(src.kind, src.path, row[1], row[2], fp):
        docs, offset = sources.transcript_docs(src.path, row[2])
        way = APPEND
    else:
        docs, offset = (sources.transcript_docs(src.path)
                        if _keeps_offset(src.kind, src.path) else (sources.extract(src), 0))
        way = WHOLE
    if row is None:
        cur = db.execute("INSERT INTO files(path, fingerprint, offset) VALUES(?, ?, ?)",
                         (str(src.path), fp, offset))
        file_id = int(cur.lastrowid or 0)
    else:
        file_id = row[0]
        if way == WHOLE:
            db.execute("DELETE FROM docs WHERE file_id=?", (file_id,))
        db.execute("UPDATE files SET fingerprint=?, offset=? WHERE id=?", (fp, offset, file_id))
    db.executemany(
        "INSERT INTO docs(file_id, kind, home, slug, run_ts, sub, turn, phase, ts, text)"
        " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(file_id, d.kind, src.home, src.slug, src.run_ts, src.sub, d.turn, d.phase, d.ts, d.text)
         for d in docs])
    return way


def drop_source(db: sqlite3.Connection, path: str) -> None:
    """Remove a file's rows, for one gone from disk."""
    db.execute("DELETE FROM docs WHERE file_id=(SELECT id FROM files WHERE path=?)", (path,))
    db.execute("DELETE FROM files WHERE path=?", (path,))
