"""The index's database file: its tables, how it is opened and how it is thrown away.

A schema change is a `SCHEMA_VERSION` bump and nothing else: the index is a cache of the
filesystem, so a file of another version is deleted and refilled from disk, never migrated.
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3
from pathlib import Path

log = logging.getLogger("rsched.readmodels.search")

DB_NAME = "search.sqlite3"
SCHEMA_VERSION = 2

# `files` holds one row per indexed file: the stat fingerprint that says whether it changed, and
# the byte offset indexed so far (0 = read whole). `docs` holds the metadata and text; the FTS
# table is external-content over it, kept in step by the insert and delete triggers, so a bare
# UPDATE of `docs.text` would never reach it.
# Porter stemming folds English inflections and passes other words through unchanged, so
# mixed-language prose still matches exact forms.
_SCHEMA = """
CREATE TABLE files (
  id INTEGER PRIMARY KEY,
  path TEXT NOT NULL UNIQUE,
  fingerprint TEXT NOT NULL,
  offset INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE docs (
  id INTEGER PRIMARY KEY,
  file_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  home TEXT NOT NULL,
  slug TEXT NOT NULL,
  run_ts TEXT NOT NULL DEFAULT '',
  sub TEXT NOT NULL DEFAULT '',
  turn INTEGER,
  phase TEXT NOT NULL DEFAULT '',
  ts TEXT NOT NULL DEFAULT '',
  text TEXT NOT NULL
);
CREATE INDEX docs_file ON docs(file_id);
CREATE VIRTUAL TABLE docs_fts USING fts5(text, content='docs', content_rowid='id',
                                         tokenize='porter unicode61');
CREATE TRIGGER docs_ai AFTER INSERT ON docs BEGIN
  INSERT INTO docs_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER docs_ad AFTER DELETE ON docs BEGIN
  INSERT INTO docs_fts(docs_fts, rowid, text) VALUES('delete', old.id, old.text);
END;
"""


def open_writer(path: Path) -> sqlite3.Connection:
    """The writer's connection to a database of the current schema, created or rebuilt empty
    where the file is absent, of another version or unreadable. A lock is raised, never healed:
    it is transient, and no reason to throw a good index away.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        return _open(path)
    except sqlite3.DatabaseError as exc:
        if _is_lock(exc):
            raise
        log.warning("search index unreadable (%s) — rebuilding from disk", exc)
        remove(path)
        return _open(path)


def open_reader(path: Path) -> sqlite3.Connection:
    """A connection for one query. WAL lets it read while the writer indexes."""
    conn = sqlite3.connect(path, check_same_thread=False)
    try:
        conn.execute("PRAGMA busy_timeout=5000")
    except BaseException:
        conn.close()
        raise
    return conn


def remove(path: Path) -> None:
    """Delete the database with its WAL files. Close the writer first: an unlinked file keeps its
    open handles alive, and rows written through one can never be read.
    """
    for suffix in ("", "-wal", "-shm"):
        with contextlib.suppress(OSError):
            Path(f"{path}{suffix}").unlink()


def _is_lock(exc: sqlite3.Error) -> bool:
    """Whether sqlite was merely busy. The class cannot say: some damage (an unsupported file
    format, an I/O error) raises the same OperationalError a lock does.
    """
    code = getattr(exc, "sqlite_errorcode", 0)   # absent on an error the binding raised itself
    return code & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def _open(path: Path) -> sqlite3.Connection:
    conn = _connect(path)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version == SCHEMA_VERSION:
            return conn
        if version != 0:
            log.info("search index schema v%s → v%s: rebuilding", version, SCHEMA_VERSION)
        conn.close()
        remove(path)
        conn = _connect(path)
        conn.executescript(_SCHEMA)
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        conn.commit()
    except BaseException:
        conn.close()
        raise
    return conn


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")   # a cache never needs full fsync
        conn.execute("PRAGMA busy_timeout=5000")
    except BaseException:
        conn.close()
        raise
    return conn
