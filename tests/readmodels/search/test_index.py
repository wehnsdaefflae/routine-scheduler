"""The search index is a cache of the files: refreshed by what changed, newest runs first and within a
budget; thrown away and rebuilt when it is damaged, never when it is only busy; and read while the
maintainer writes it."""

import asyncio
import shutil
import sqlite3
from pathlib import Path

import pytest

from rsched.config import ServerConfig
from rsched.readmodels.search import SearchIndex, maintainer, schema
from search_tree import search_tree


@pytest.fixture
def server(tmp_path, make_routine) -> ServerConfig:
    return search_tree(tmp_path, make_routine(slug="alpha"))


@pytest.fixture
def index(server):
    idx = SearchIndex(server)
    idx.refresh()
    yield idx
    idx.close()


def test_a_refresh_reads_only_what_changed(server, index):
    """And nothing on an index that is current."""
    stats = index.refresh()
    assert stats["indexed"] == 0 and stats["pending"] == 0
    ledger = server.routines_home / "alpha" / "LEDGER.md"
    ledger.write_text(ledger.read_text(encoding="utf-8") + "\n### run 2 — brontosaurus audit\n",
                      encoding="utf-8")
    assert index.refresh()["indexed"] == 1
    assert index.search("brontosaurus")


def test_what_retention_removed_is_found_no_more(server, index):
    """Its rows leave with the file."""
    assert index.search("okapi")
    before = index.refresh()["files"]
    shutil.rmtree(server.routines_home / "alpha" / "runs" / "20260601-110000")
    stats = index.refresh()
    assert stats["files"] == before - 1
    assert index.search("okapi") == []


def test_an_index_that_was_deleted_is_rebuilt_from_the_files(server, index):
    """It holds nothing of its own."""
    db_path = index.path
    assert db_path.exists()
    index.close()
    for suffix in ("", "-wal", "-shm"):
        Path(f"{db_path}{suffix}").unlink(missing_ok=True)
    fresh = SearchIndex(server)
    fresh.refresh()
    assert fresh.search("zeppelin")
    fresh.close()


def test_a_pass_without_time_still_indexes_one_file(server):
    """So a backlog always shrinks, and what it owes is counted."""
    idx = SearchIndex(server)
    stats = idx.refresh(budget_s=0)
    assert stats["indexed"] == 1
    assert stats["pending"] == stats["files"] - 1 > 0
    idx.refresh()
    assert idx.refresh()["pending"] == 0
    idx.close()


def test_the_newest_run_is_indexed_first(server):
    """It is what a person looks for."""
    idx = SearchIndex(server)
    idx.refresh(budget_s=0)
    assert idx.search("seventeen")
    assert idx.search("zeppelin") == []
    idx.close()


def test_a_damaged_index_met_by_a_query_is_thrown_away(server, index):
    """The query answers empty and the next pass rebuilds it."""
    assert index.search("zeppelin")
    index.close()
    index.path.write_bytes(b"not a database at all" * 200)

    assert index.search("zeppelin") == []
    assert not index.path.exists()

    index.refresh()
    assert index.search("zeppelin")


def test_damage_past_the_first_page_met_by_the_writer_is_rebuilt(server, index):
    """The header still reads, so it shows only in the pass, which would otherwise raise for ever.
    """
    index.close()
    image = bytearray(index.path.read_bytes())
    assert len(image) > 4096
    image[4096:] = b"\xa5" * (len(image) - 4096)
    index.path.write_bytes(bytes(image))

    stats = index.refresh()
    assert stats["pending"] == 0 and stats["indexed"] == stats["files"]
    assert index.search("zeppelin")


def test_damage_sqlite_reports_as_an_operational_error_is_rebuilt(index):
    """That is the class a lock raises, and taken for one it would answer busy until somebody
    deleted the file."""
    index.close()
    raw = bytearray(index.path.read_bytes())
    raw[47] = 255                                   # the header's schema format number
    index.path.write_bytes(raw)
    index.refresh()
    assert index.search("zeppelin")


def test_a_locked_index_is_never_discarded(server, index, monkeypatch):
    """A busy moment is no damage: the query answers empty and the file stays."""
    def boom(*_a, **_kw):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(index, "_match", boom)
    assert index.search("zeppelin") == []
    assert index.path.exists()


def test_a_lock_met_while_opening_the_writer_is_raised_and_the_index_kept(index, monkeypatch):
    """Its error is a kind of the one damage raises."""
    index.close()
    size = index.path.stat().st_size

    def locked(_path):
        exc = sqlite3.OperationalError("database is locked")
        exc.sqlite_errorcode = sqlite3.SQLITE_BUSY
        raise exc

    with monkeypatch.context() as patched:
        patched.setattr(schema, "_open", locked)
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            index.refresh()
    assert index.path.stat().st_size == size
    assert index.search("zeppelin")


def test_a_lock_met_during_a_pass_is_raised_and_the_index_kept(index, monkeypatch):
    """The next pass goes on from it; a rebuild would read every file again."""
    def locked(*_a):
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patched:
        patched.setattr(index, "_refresh_pass", locked)
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            index.refresh()
    assert index.search("zeppelin")
    assert index.refresh()["indexed"] == 0


def test_a_discard_leaves_no_writer_on_the_unlinked_file(server, index, monkeypatch):
    """The maintainer waits for the lock: let in between the closing and the removal, it would
    reopen the old file and index into one nobody can read. It runs in that gap here."""
    real_close = index.close

    def close_then_the_maintainer_refreshes():
        real_close()
        index.refresh()

    monkeypatch.setattr(index, "close", close_then_the_maintainer_refreshes)
    index._discard_cache()
    monkeypatch.undo()

    assert not index.path.exists()
    index.refresh()
    assert index.search("zeppelin")


def test_a_shut_down_index_opens_no_connection_behind_the_close(server):
    """A pass already running in its worker thread outlives the cancelled maintainer, and nobody
    would close what it opened."""
    idx = SearchIndex(server)
    idx.refresh(budget_s=0)
    idx.shutdown()
    with pytest.raises(RuntimeError, match="shut down"):
        idx.refresh()
    assert idx._conn is None


def test_a_query_never_queues_behind_the_maintainers_pass(server, index):
    """The writer's lock is held throughout here, so a call that waited for it would never return: the
    refresh says that one is running, with the last finished pass's counts, and the search reads the
    index as it stands. Before any pass has finished it owes something."""
    with index._lock:
        stats = index.refresh(budget_s=2.0, wait=False)
        assert (stats["refreshing"], stats["indexed"]) == (True, 0)
        assert stats["files"] > 0
        assert index.search("zeppelin")
    cold = SearchIndex(server)
    with cold._lock:
        assert cold.refresh(budget_s=2.0, wait=False)["pending"] >= 1
    cold.close()


def test_the_maintainer_survives_a_failed_pass_and_drains_a_backlog_without_the_idle_pause(
        monkeypatch):
    """A pass that raised is tried again after the pause, one that left files is followed at once,
    and only the shutdown ends it."""
    passes = iter([OSError("disk"), {"pending": 3}, {"pending": 0}])
    pauses = []

    class Index:
        def refresh(self, _budget_s):
            outcome = next(passes)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    async def pause(seconds):
        pauses.append(seconds)
        if len(pauses) == 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(maintainer.asyncio, "sleep", pause)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(maintainer.maintain(Index()))
    assert pauses == [maintainer.IDLE_INTERVAL_S, maintainer.BACKLOG_INTERVAL_S,
                      maintainer.IDLE_INTERVAL_S]
