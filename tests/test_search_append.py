"""Append-only indexing of a growing transcript (`src/rsched/readmodels/search/incremental.py`): the docs a
whole-file re-extract would write are byte-identical to the ones two append passes write, a
partial final line is held back and then indexed exactly once, an append preserves the rows
already there instead of deleting and re-inserting them, every non-growth case (a shrunk file, a
new inode from an atomic rewrite, a rotated .gz, a non-transcript kind, no stored offset) falls
back to the whole-file path, and a v1 index is migrated by the pure-cache rebuild rather than by
an ALTER TABLE.
"""

import gzip
import json
import sqlite3

import pytest
import yaml

from rsched.config import ServerConfig
from rsched.readmodels.search import SearchIndex
from rsched.readmodels.search.incremental import APPEND, WHOLE, appendable, index_source
from rsched.readmodels.search.sources import SourceFile

SAYS = ["quantum telemetry captured", "chartreuse probe pulses", "narwhal census complete",
        "okapi survey filed", "zeppelin telemetry migrated", "walrus feed checked"]
RUN_TS = "20260701-120000"


def _event(n: int) -> dict:
    return {"ts": f"2026-07-01T12:00:{n:02d}+00:00", "type": "assistant_action", "turn": n,
            "phase": "gather", "payload": {"say": SAYS[n], "kind": "util", "name": "x"}}


def _lines(count: int, start: int = 0) -> str:
    return "".join(json.dumps(_event(n)) + "\n" for n in range(start, start + count))


def _home(tmp_path, name: str) -> ServerConfig:
    """An instance home with one routine `alpha` holding one run, and nothing else indexable."""
    base = tmp_path / name
    d = base / "routines" / "alpha"
    (d / "runs" / RUN_TS).mkdir(parents=True)
    (d / "routine.yaml").write_text(yaml.safe_dump({"name": "A", "slug": "alpha",
                                                    "description": "a routine."}),
                                    encoding="utf-8")
    return ServerConfig(routines_home=base / "routines",
                        conversations_home=base / "conversations",
                        background_home=base / "background",
                        libraries_home=base / "library")


def _transcript(server: ServerConfig):
    return server.routines_home / "alpha" / "runs" / RUN_TS / "transcript.jsonl"


def _write(server: ServerConfig, text: str, *, append: bool = False) -> None:
    with _transcript(server).open("a" if append else "w", encoding="utf-8") as fh:
        fh.write(text)


def _rows(index: SearchIndex) -> list[tuple]:
    """Every doc with the metadata it inherited, keyed by its file's path RELATIVE to the home —
    so two separately built indexes compare row for row with no row id or file id in the way.
    """
    sql = ("SELECT f.path, d.kind, d.home, d.slug, d.run_ts, d.sub, d.turn, d.phase, d.ts, d.text"
           " FROM docs d JOIN files f ON f.id = d.file_id")
    home = str(index.server.routines_home)
    return sorted((path.replace(home, ""), *rest)
                  for path, *rest in index._db().execute(sql).fetchall())


def _state(index: SearchIndex) -> tuple[int, int]:
    """The transcript's stored (offset, doc count)."""
    row = index._db().execute(
        "SELECT f.offset, (SELECT COUNT(*) FROM docs WHERE file_id = f.id) FROM files f"
        " WHERE f.path LIKE '%transcript.jsonl'").fetchone()
    return (row[0], row[1])


@pytest.fixture
def grown(tmp_path):
    """One home whose transcript holds three events, already indexed."""
    server = _home(tmp_path, "grown")
    _write(server, _lines(3))
    index = SearchIndex(server)
    index.refresh()
    yield server, index
    index.close()


def test_one_pass_and_two_pass_indexes_hold_identical_docs(tmp_path):
    """The heart of the item: a transcript indexed whole and the identical file indexed in two
    passes (half, then the rest) leave the same docs table, row for row, ignoring row ids — so
    appending changes only WHEN text is written, never WHAT is searchable.
    """
    whole, split = _home(tmp_path, "whole"), _home(tmp_path, "split")
    text = _lines(6)
    half = text.index("\n", len(text) // 2) + 1

    _write(whole, text)
    one_pass = SearchIndex(whole)
    one_pass.refresh()

    _write(split, text[:half])
    two_pass = SearchIndex(split)
    two_pass.refresh()
    _write(split, text[half:], append=True)
    assert two_pass.refresh()["indexed"] == 1   # only the transcript was touched

    try:
        assert _rows(two_pass) == _rows(one_pass)
        assert _state(two_pass) == _state(one_pass) == (len(text), 6)
    finally:
        one_pass.close()
        two_pass.close()


def test_a_grown_transcript_keeps_the_rows_it_already_had(grown):
    """An append INSERTs only the new events and leaves the docs already indexed untouched —
    the write amplification this item removes. Proved by TAMPERING with an indexed row before
    the append: a whole-file re-extract would overwrite it, so its survival is what shows the
    file's text was not re-extracted and re-written (row ids cannot show it — SQLite reuses
    them after a DELETE, so a rebuilt table comes back with the very same ids).
    """
    server, index = grown
    assert _state(index) == (len(_lines(3)), 3)
    # Tampered in the `docs` table and read back from it, never through search(): docs_fts is
    # external-content with INSERT/DELETE triggers only, so a bare UPDATE never reaches it.
    index._db().execute("UPDATE docs SET text='tampered marmoset' WHERE id="
                        "(SELECT MIN(id) FROM docs)")
    index._db().commit()

    _write(server, _lines(3, start=3), append=True)
    index.refresh()

    texts = {r[0] for r in index._db().execute("SELECT text FROM docs").fetchall()}
    assert "tampered marmoset" in texts        # the row already indexed was not re-written
    assert _state(index) == (len(_lines(6)), 6)
    assert index.search("narwhal census")      # and the appended prose is searchable


def test_a_partial_final_line_is_held_back_then_indexed_exactly_once(grown):
    """`read_events` stops its offset before an unfinished line, so a half-written event yields no
    doc and does not move the offset; when the line is completed the next pass picks it up from
    there and the doc appears exactly once, never twice and never not at all.
    """
    server, index = grown
    at_three = _state(index)
    full = json.dumps(_event(3)) + "\n"
    cut = len(full) // 2

    _write(server, full[:cut], append=True)    # mid-write: a partial final line
    index.refresh()
    assert _state(index) == at_three           # no doc, and the offset did not move past it
    assert index.search("okapi survey") == []

    _write(server, full[cut:], append=True)    # the writer finishes the line
    index.refresh()
    assert _state(index) == (at_three[0] + len(full), 4)
    assert len(index.search("okapi survey")) == 1


def test_a_rewritten_transcript_falls_back_to_the_whole_file_path(grown):
    """A file replaced rather than appended to (atomic_write renames a fresh tmp file into place,
    so the inode changes) is re-extracted whole: its rows are rebuilt, nothing from the old file
    survives, and the stored offset follows the new content.
    """
    server, index = grown
    _transcript(server).unlink()               # a new inode, like a rename into place
    _write(server, _lines(2, start=3))
    index.refresh()

    # Two docs and an offset of the NEW file's length: an append would have left the three
    # old docs in place and counted five. (Row ids cannot show this — SQLite reuses them
    # after a DELETE, so the rebuilt rows come back as ids 1 and 2.)
    assert _state(index) == (len(_lines(2, start=3)), 2)
    assert index.search("quantum telemetry") == []
    assert index.search("okapi survey")


def test_a_truncated_transcript_falls_back_to_the_whole_file_path(grown):
    """A SHRUNK file is not growth: it is re-extracted whole, so the docs of events that are gone
    go with it instead of lingering behind an offset past the new end.
    """
    server, index = grown
    _write(server, _lines(1))
    index.refresh()

    assert _state(index) == (len(_lines(1)), 1)
    assert index.search("narwhal census") == []
    assert index.search("quantum telemetry")


def test_only_a_grown_plain_transcript_is_appendable(tmp_path):
    """The fallback matrix in one place: appending needs a transcript, a plain file, a stored
    offset, the same inode and a size that grew past it. A rotated .gz is excluded because its
    stat size counts COMPRESSED bytes, which say nothing about an uncompressed offset.
    """
    plain = tmp_path / "transcript.jsonl"
    rotated = tmp_path / "transcript.jsonl.gz"
    grew = ("7:1:200", 10, "7:2:400")

    assert appendable("transcript", plain, *grew)
    assert not appendable("result", plain, *grew)              # not a transcript
    assert not appendable("transcript", rotated, *grew)        # compressed bytes
    assert not appendable("transcript", plain, "7:1:200", 0, "7:2:400")    # no offset yet
    assert not appendable("transcript", plain, "9:1:200", 10, "7:2:400")   # a new inode
    assert not appendable("transcript", plain, "7:1:400", 10, "7:2:200")   # it shrank
    assert not appendable("transcript", plain, "7:1:200", 500, "7:2:400")  # offset past the end
    assert not appendable("transcript", plain, "", 10, "7:2:400")          # vanished at stat
    assert not appendable("transcript", plain, "7:1:200", 10, "")          # vanished at stat


def test_a_rotated_gz_transcript_is_indexed_whole(tmp_path):
    """A gz archive never grows, so it takes the whole-file path every time and keeps offset 0 —
    the offset column stays meaningful for exactly the files it describes.
    """
    server = _home(tmp_path, "rotated")
    path = server.routines_home / "alpha" / "runs" / RUN_TS / "transcript.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write(_lines(2))
    index = SearchIndex(server)
    try:
        index.refresh()
        src = SourceFile(path, "routine", "alpha", RUN_TS, kind="transcript")
        assert index_source(index._db(), src) == WHOLE
        row = index._db().execute("SELECT offset FROM files WHERE path=?",
                                  (str(path),)).fetchone()
        assert row[0] == 0
        assert index.search("chartreuse probe")
    finally:
        index.close()


def test_a_plain_transcript_reports_which_path_it_took(grown):
    """`index_source` names its own route, so the dispatch is observable: a cold row is written
    whole, and the same file grown is appended to.
    """
    server, index = grown
    db = index._db()
    src = SourceFile(_transcript(server), "routine", "alpha", RUN_TS, kind="transcript")
    db.execute("DELETE FROM files WHERE path=?", (str(src.path),))

    assert index_source(db, src) == WHOLE      # nothing known about it yet
    _write(server, _lines(1, start=3), append=True)
    assert index_source(db, src) == APPEND


def test_a_v1_index_is_rebuilt_rather_than_altered(tmp_path):
    """The schema bump needs no migration path: the index is a pure cache, so a v1 file (its
    `files` table has no offset column) is thrown away and rebuilt from disk at open — the one
    migration that cannot leave a half-migrated cache behind.
    """
    server = _home(tmp_path, "v1")
    _write(server, _lines(3))
    path = server.routines_home / ".control" / "search.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    old = sqlite3.connect(path)
    old.executescript("CREATE TABLE files (id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE,"
                      " fingerprint TEXT NOT NULL); PRAGMA user_version=1;")
    old.commit()
    old.close()

    index = SearchIndex(server)
    try:
        index.refresh()
        assert index._db().execute("PRAGMA user_version").fetchone()[0] == 2
        cols = {r[1] for r in index._db().execute("PRAGMA table_info(files)").fetchall()}
        assert "offset" in cols
        assert _state(index) == (len(_lines(3)), 3)
        assert index.search("quantum telemetry")
    finally:
        index.close()
