"""The search index in use: budgeted refresh passes over the sources, and ranked queries.

The files stay the only truth: every pass re-stats them, reindexes what changed and drops what is
gone, so there is no invalidation protocol to get wrong, and a damaged index is thrown away and
refilled. One process writes it, the daemon. The writer sits behind a lock; a query opens its own
connection and never waits for a pass.
"""

from __future__ import annotations

import contextlib
import logging
import re
import sqlite3
import threading
import time

from rsched.config import ServerConfig

from . import incremental, schema, sources

log = logging.getLogger("rsched.readmodels.search")

# A snippet marks its matches with these private-use characters, so no HTML rides the payload;
# static/components/chrome/search-box.js splits on the same two.
MARK_START, MARK_END = "\ue000", "\ue001"
MAX_LIMIT = 200
#: A long pass commits every this many files, so readers see its progress and a crash keeps it.
COMMIT_EVERY = 50


class SearchIndex:
    """The process's one handle on the index; the writer's connection opens on first use."""

    def __init__(self, server: ServerConfig):
        self.server = server
        self.path = server.routines_home / ".control" / schema.DB_NAME
        self._lock = threading.Lock()   # the writer's: refresh, discard, close
        self._conn: sqlite3.Connection | None = None
        self._shut = False
        # the counts of the last pass that finished — what a query reports while another runs
        self._last: dict | None = None

    def close(self) -> None:
        """Close the writer; the next refresh reopens it."""
        with self._lock:
            self._close_locked()

    def shutdown(self) -> None:
        """Close for good. A refresh still running in a worker thread must not open a connection
        behind this close, because nobody would ever close it.
        """
        self._shut = True
        self.close()

    def refresh(self, budget_s: float | None = None, *, wait: bool = True) -> dict:
        """One incremental pass: `{indexed, pending, files}`, where `pending` counts the files
        not yet confirmed fresh. `budget_s` bounds it, checked AFTER each file, so every pass
        makes progress and the next one continues.

        `wait=False` is for a query: while another pass runs it answers at once with the last
        finished pass's counts and `refreshing: True`. Before any pass has finished, `pending` is
        1, which tells the console that results may be incomplete.

        A corrupt database is thrown away and the pass starts over. A lock or busy timeout is
        raised: it is transient, never a reason to discard a good index.
        """
        t0 = time.monotonic()
        if not self._lock.acquire(blocking=wait):
            last = self._last or {"pending": 1, "files": 0}
            return {**last, "indexed": 0, "refreshing": True}
        try:
            try:
                stats = self._refresh_pass(t0, budget_s)
            except sqlite3.OperationalError:
                raise
            except sqlite3.DatabaseError as exc:
                log.warning("search index unreadable during refresh (%s) — rebuilding from disk",
                            exc)
                self._discard_locked()
                stats = self._refresh_pass(t0, budget_s)
            self._last = stats
            return stats
        finally:
            self._lock.release()

    def search(self, q: str, limit: int = 50) -> list[dict]:
        """Ranked hits for `q`. FTS5 syntax (phrases, OR, NEAR, prefix*) works; a query its
        parser rejects is retried as plain phrases, so nobody sees a syntax error. Raises
        ValueError on an empty or unsearchable query.
        """
        q = q.strip()
        if not q:
            raise ValueError("empty query")
        limit = max(1, min(int(limit), MAX_LIMIT))
        if not self.path.exists():
            return []
        try:
            with contextlib.closing(schema.open_reader(self.path)) as conn:
                try:
                    return self._match(conn, q, limit)
                except sqlite3.OperationalError:
                    try:
                        return self._match(conn, _escape_query(q), limit)
                    except sqlite3.OperationalError:
                        return []   # schema not created yet (first boot, empty cache)
        except sqlite3.OperationalError:
            raise          # a lock or timeout is transient — never discard the index for it
        except sqlite3.DatabaseError as exc:
            # A reader opens its own connection, so it can meet damage the writer has not:
            # discard here too, and the next refresh rebuilds.
            log.warning("search index unreadable at query time (%s) — discarding the cache",
                        exc)
            self._discard_cache()
            return []

    # ---- the writer: every method below but `_discard_cache` runs under `_lock` -------------

    def _db(self) -> sqlite3.Connection:
        """The writer's connection, opened on first use."""
        if self._conn is None:
            if self._shut:
                raise RuntimeError("the search index is shut down")
            self._conn = schema.open_writer(self.path)
        return self._conn

    def _refresh_pass(self, t0: float, budget_s: float | None) -> dict:
        """Drop the files gone from disk, then index the changed ones, newest run first. The
        budget counts from `t0` and covers the stats as well as the indexing.
        """
        db = self._db()
        found = {str(s.path): s for s in sources.iter_sources(self.server)}
        known = dict(db.execute("SELECT path, fingerprint FROM files").fetchall())
        for path in known.keys() - found.keys():
            incremental.drop_source(db, path)
        candidates = sorted(found.items(), key=lambda item: item[1].run_ts, reverse=True)
        indexed = scanned = 0
        for path, src in candidates:
            if incremental.fingerprint(src.path) != known.get(path):
                incremental.index_source(db, src)
                indexed += 1
                if indexed % COMMIT_EVERY == 0:
                    db.commit()
            scanned += 1
            if budget_s is not None and time.monotonic() - t0 >= budget_s:
                break
        db.commit()
        return {"indexed": indexed, "pending": len(candidates) - scanned, "files": len(found)}

    def _close_locked(self) -> None:
        if self._conn is not None:
            with contextlib.suppress(sqlite3.Error):
                self._conn.close()
            self._conn = None

    def _discard_locked(self) -> None:
        """Throw the index away. Closing and unlinking share ONE critical section: a refresh
        between them would reopen the writer on a file about to be unlinked, and index into
        something no search can read.
        """
        self._close_locked()
        schema.remove(self.path)

    def _discard_cache(self) -> None:
        with self._lock:
            self._discard_locked()

    @staticmethod
    def _match(db: sqlite3.Connection, fts_query: str, limit: int) -> list[dict]:
        rows = db.execute(
            "SELECT d.kind, d.home, d.slug, d.run_ts, d.sub, d.turn, d.phase, d.ts,"
            "       snippet(docs_fts, 0, ?, ?, ' … ', 14)"
            "  FROM docs_fts JOIN docs d ON d.id = docs_fts.rowid"
            " WHERE docs_fts MATCH ? ORDER BY bm25(docs_fts) LIMIT ?",
            (MARK_START, MARK_END, fts_query, limit)).fetchall()
        return [{"kind": r[0], "home": r[1], "slug": r[2], "run_ts": r[3], "sub": r[4],
                 "turn": r[5], "phase": r[6], "ts": r[7], "snippet": r[8]} for r in rows]


def _escape_query(q: str) -> str:
    """Free text as FTS5 its parser always accepts: each word a quoted phrase (all must match), a
    trailing * kept as a prefix query. Raises ValueError when no word is left.
    """
    tokens = []
    for raw in q.split():
        prefix = raw.endswith("*")
        term = raw.rstrip("*").replace('"', '""')
        if not re.search(r"\w", term, re.UNICODE):
            continue   # punctuation-only tokens match nothing and can confuse the parser
        tokens.append(f'"{term}"*' if prefix else f'"{term}"')
    if not tokens:
        raise ValueError("query has no searchable terms")
    return " ".join(tokens)
