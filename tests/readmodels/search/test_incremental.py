"""A growing transcript is indexed by what was appended to it: the same rows as reading it whole, a half
line held back until it is finished, and every other change read whole."""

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


def test_two_passes_leave_the_rows_one_would(tmp_path):
    """Row for row: appending changes when a text is written and never what can be found."""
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
    """Shown by an indexed row that was tampered with: read whole, the file would put it right. Row
    numbers cannot show it, since the database hands them out again."""
    server, index = grown
    assert _state(index) == (len(_lines(3)), 3)
    index._db().execute("UPDATE docs SET text='tampered marmoset' WHERE id="
                        "(SELECT MIN(id) FROM docs)")
    index._db().commit()

    _write(server, _lines(3, start=3), append=True)
    index.refresh()

    texts = {r[0] for r in index._db().execute("SELECT text FROM docs").fetchall()}
    assert "tampered marmoset" in texts        # the row already indexed was not re-written
    assert _state(index) == (len(_lines(6)), 6)
    assert index.search("narwhal census")      # and the appended prose is searchable


def test_a_half_written_line_is_held_back_and_indexed_once_when_finished(grown):
    """Neither lost nor doubled."""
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


def test_a_replaced_transcript_is_read_whole(grown):
    """A new file under the old name: nothing of the old one stays, and the offset is the new one's.
    """
    server, index = grown
    new = _transcript(server).with_name("new.jsonl")      # longer than the old one, too
    new.write_text(_lines(5, start=1), encoding="utf-8")
    new.replace(_transcript(server))
    index.refresh()

    assert _state(index) == (len(_lines(5, start=1)), 5)
    assert index.search("quantum telemetry") == []
    assert index.search("okapi survey")


def test_a_shorter_transcript_is_read_whole(grown):
    """What is gone from it is found no more."""
    server, index = grown
    _write(server, _lines(1))
    index.refresh()

    assert _state(index) == (len(_lines(1)), 1)
    assert index.search("narwhal census") == []
    assert index.search("quantum telemetry")


def test_only_a_grown_plain_transcript_is_appendable(tmp_path):
    """A compressed one's size says nothing about an offset into its text."""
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


def test_a_compressed_transcript_is_read_whole(tmp_path):
    """It never grows, and keeps no offset."""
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


def test_an_unknown_file_is_read_whole_and_a_grown_one_appended_to(grown):
    """And the call says which."""
    server, index = grown
    db = index._db()
    src = SourceFile(_transcript(server), "routine", "alpha", RUN_TS, kind="transcript")
    db.execute("DELETE FROM files WHERE path=?", (str(src.path),))

    assert index_source(db, src) == WHOLE      # nothing known about it yet
    _write(server, _lines(1, start=3), append=True)
    assert index_source(db, src) == APPEND


def test_an_index_of_another_schema_is_rebuilt(tmp_path):
    """A cache needs no migration: the file of an older version, without the column for the offset,
    is thrown away at opening."""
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
