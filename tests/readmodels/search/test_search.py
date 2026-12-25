"""Instance-wide full-text search: index build over a fixture tree (both homes, gz
transcripts, subruns), incremental refresh, retention pruning, cache rebuild, query
escaping/injection safety, and the /api/search endpoint.
"""

import asyncio
import gzip
import json
import shutil

import pytest
import yaml
from fastapi.testclient import TestClient

from rsched.config import ServerConfig
from rsched.core.paths import atomic_write_json
from rsched.readmodels.search import SearchIndex, maintainer
from rsched.readmodels.search.index import MARK_END, MARK_START, _escape_query
from rsched.readmodels.search.sources import extract, iter_sources
from servers import authed_client, make_test_server


def _write_events(path, events):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for ev in events:
            fh.write(json.dumps(ev) + "\n")


def _build_tree(tmp_path, make_routine):
    """A fixture instance: one routine with two runs (one gz, one with a subrun),
    ledger/memory/decision/recipe files, plus one conversation."""
    d = make_routine(slug="alpha")
    (d / "LEDGER.md").write_text("# LEDGER\n\n### run 1 — zeppelin telemetry feed migrated\n",
                                 encoding="utf-8")
    (d / ".memory").mkdir()
    (d / ".memory" / "note-a.md").write_text("mnemonic pattern for retries", encoding="utf-8")
    (d / ".memory" / "INDEX.md").write_text("- [note-a](note-a.md) — xylograph", encoding="utf-8")
    (d / "stages").mkdir()
    (d / "stages" / "check.md").write_text("# Step: check\nverify the flux capacitor",
                                           encoding="utf-8")
    (d / "questions" / "pending").mkdir(parents=True)
    atomic_write_json(d / "questions" / "pending" / "q1.json",
                      {"qid": "q1", "question": "Deploy the kraken tonight?", "mode": "deferred",
                       "options": ["yes", "no"], "default": "no", "asked": "20260714-070000"})
    run = d / "runs" / "20260701-120000"
    _write_events(run / "transcript.jsonl", [
        {"type": "header", "run_id": "alpha:20260701-120000"},
        {"ts": "2026-07-01T12:00:05+00:00", "type": "assistant_action", "turn": 1,
         "phase": "gather", "payload": {"say": "quantum telemetry captured from the probe",
                                        "kind": "util", "name": "x",
                                        "note": "probe emits chartreuse pulses"}},
        {"ts": "2026-07-01T12:00:06+00:00", "type": "question", "turn": 2,
         "payload": {"qid": "q9", "mode": "blocking", "question": "proceed with the zebra?"}},
        {"ts": "2026-07-01T12:00:07+00:00", "type": "answer",
         "payload": {"qid": "q9", "text": "yes, zebra approved", "source": "web"}},
        {"ts": "2026-07-01T12:00:08+00:00", "type": "user_injection",
         "payload": {"text": "please also check the walrus feed"}},
        {"ts": "2026-07-01T12:00:09+00:00", "type": "user_injection",
         "payload": {"text": "[engine] xylophone maintenance note", "source": "engine"}},
        {"ts": "2026-07-01T12:00:20+00:00", "type": "finish", "turn": 3,
         "payload": {"status": "ok", "summary": "telemetry archived, zebra checked",
                     "authored": True}},
    ])
    (run / "result.md").write_text("Final: zebra checked.", encoding="utf-8")
    (run / "history").mkdir()
    (run / "history" / "001-early.md").write_text("archived unicorn negotiation detail",
                                                  encoding="utf-8")
    _write_events(run / "sub" / "1" / "transcript.jsonl", [
        {"ts": "2026-07-01T12:00:10+00:00", "type": "assistant_action", "turn": 1,
         "payload": {"say": "narwhal analysis in the child task", "kind": "util", "name": "x"}},
    ])
    _write_events(run / "sub" / "1" / "sub" / "2" / "transcript.jsonl", [
        {"ts": "2026-07-01T12:00:11+00:00", "type": "assistant_action", "turn": 1,
         "payload": {"say": "aardvark census by the grandchild", "kind": "util", "name": "x"}},
    ])
    old = d / "runs" / "20260601-110000"
    old.mkdir(parents=True)
    with gzip.open(old / "transcript.jsonl.gz", "wt", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": "t", "type": "assistant_action", "turn": 1,
                             "payload": {"say": "gzipped okapi survey", "kind": "util"}}) + "\n")

    conv = tmp_path / "conversations" / "c-plan"
    (conv / "runs").mkdir(parents=True)
    (conv / "routine.yaml").write_text(yaml.safe_dump(
        {"slug": "c-plan", "description": "a chat", "kind": "conversation"}), encoding="utf-8")
    (conv / "instruction.md").write_text("Help me plan the vaporwave playlist", encoding="utf-8")
    _write_events(conv / "runs" / "20260702-100000" / "transcript.jsonl", [
        {"ts": "2026-07-02T10:00:20+00:00", "type": "finish", "turn": 2,
         "payload": {"status": "ok", "summary": "playlist drafted, seventeen tracks",
                     "authored": True}},
    ])
    return d


@pytest.fixture
def server(tmp_path, make_routine) -> ServerConfig:
    _build_tree(tmp_path, make_routine)
    return ServerConfig(routines_home=tmp_path / "routines",
                        conversations_home=tmp_path / "conversations",
                        background_home=tmp_path / "background",
                        libraries_home=tmp_path / "library")


@pytest.fixture
def index(server):
    idx = SearchIndex(server)
    idx.refresh()
    yield idx
    idx.close()


def _one(index, q, **expect):
    hits = index.search(q)
    assert hits, f"no hits for {q!r}"
    hit = hits[0]
    for key, want in expect.items():
        assert hit[key] == want, f"{q!r}: {key}={hit[key]!r}, expected {want!r}"
    return hit


def test_kinds_and_metadata(index):
    _one(index, "zeppelin", kind="ledger", home="routine", slug="alpha", run_ts="")
    _one(index, "mnemonic", kind="memory")
    _one(index, "kraken", kind="decision", ts="20260714-070000")
    _one(index, "capacitor", kind="recipe")
    hit = _one(index, "quantum telemetry", kind="say", run_ts="20260701-120000",
               turn=1, phase="gather")
    assert MARK_START in hit["snippet"] and MARK_END in hit["snippet"]
    _one(index, "chartreuse", kind="note")
    _one(index, "walrus", kind="user_message")
    _one(index, "zebra approved", kind="answer")
    _one(index, "proceed", kind="question")
    _one(index, "unicorn", kind="history")
    _one(index, "narwhal", kind="say", sub="1")
    _one(index, "aardvark", kind="say", sub="1/2")   # a child's child: its own sub/ nests
    _one(index, "okapi", run_ts="20260601-110000")   # the gzipped transcript
    _one(index, "vaporwave", home="conversation", slug="c-plan", kind="instruction")
    _one(index, "seventeen", home="conversation", kind="finish")


def test_engine_injections_and_memory_index_excluded(index):
    assert index.search("xylophone") == []   # source=engine injection
    assert index.search("xylograph") == []   # .memory/INDEX.md is derived, not indexed


def test_incremental_refresh(server, index):
    stats = index.refresh()
    assert stats["indexed"] == 0 and stats["pending"] == 0   # warm index: nothing to redo
    ledger = server.routines_home / "alpha" / "LEDGER.md"
    ledger.write_text(ledger.read_text(encoding="utf-8") + "\n### run 2 — brontosaurus audit\n",
                      encoding="utf-8")
    assert index.refresh()["indexed"] == 1   # ONLY the changed file was reindexed
    _one(index, "brontosaurus", kind="ledger")


def test_prune_on_retention(server, index):
    assert index.search("okapi")
    before = index.refresh()["files"]
    shutil.rmtree(server.routines_home / "alpha" / "runs" / "20260601-110000")
    stats = index.refresh()
    assert stats["files"] == before - 1
    assert index.search("okapi") == []


def test_pure_cache_rebuilds(server, index):
    from pathlib import Path

    db_path = index.path
    assert db_path.exists()
    index.close()
    for suffix in ("", "-wal", "-shm"):
        Path(f"{db_path}{suffix}").unlink(missing_ok=True)
    fresh = SearchIndex(server)
    fresh.refresh()
    assert fresh.search("zeppelin")
    fresh.close()


def test_corrupt_index_self_heals_at_query_time(server, index):
    """F356: corruption reached the QUERY seam and stuck. `_db()` heals the WRITER, but a
    search opens its own read connection — so a malformed image made every search raise
    until something happened to reopen the writer. The index is a pure cache: a query that
    meets a corrupt file discards it and answers empty, and the next refresh rebuilds."""
    assert index.search("zeppelin")                 # healthy to start with
    index.close()
    index.path.write_bytes(b"not a database at all" * 200)

    assert index.search("zeppelin") == []           # heals instead of raising
    assert not index.path.exists()                  # the cache was thrown away

    index.refresh()                                 # rebuilt from the flat files
    assert index.search("zeppelin")


def test_a_locked_index_is_never_discarded(server, index, monkeypatch):
    """The self-heal must fire on CORRUPTION only — an OperationalError is transient
    (a lock, a busy timeout) and discarding a good index for one would be a real loss."""
    import sqlite3

    def boom(*_a, **_kw):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(index, "_match", boom)
    assert index.search("zeppelin") == []           # answers empty, like an unbuilt schema
    assert index.path.exists()                      # but the cache is NOT thrown away


def test_a_lock_met_while_opening_the_writer_is_raised_and_the_index_kept(index, monkeypatch):
    """sqlite's lock error is a subclass of the error corruption raises, so healing the one at
    open must not catch the other: a busy moment would cost a full rebuild."""
    import sqlite3

    from rsched.readmodels.search import schema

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


def test_damage_sqlite_reports_as_an_operational_error_is_rebuilt(index):
    """An unsupported schema format raises the class a lock raises; taken for one, it would
    answer every search with "busy" until somebody deleted the file."""
    index.close()
    raw = bytearray(index.path.read_bytes())
    raw[47] = 255                                   # the header's schema format number
    index.path.write_bytes(raw)
    index.refresh()
    assert index.search("zeppelin")


def test_the_search_box_splits_snippets_on_the_servers_own_sentinels():
    """The two characters are spelled once per language; a drift would show them raw."""
    from pathlib import Path

    js = (Path(__file__).parents[3] / "static/components/chrome/search-box.js").read_text("utf-8")
    for name, mark in (("MARK_START", MARK_START), ("MARK_END", MARK_END)):
        assert f'const {name} = "\\u{ord(mark):04x}";' in js


def test_corruption_the_writer_meets_heals_like_corruption_a_reader_meets(server, index):
    """F356 healed corruption at the QUERY seam only, and `/api/search` refreshes BEFORE it
    queries. `_db()` proves the header readable at open; damage past it surfaced in `refresh()`
    as "database disk image is malformed" — a 500 on every search and a maintainer warning a
    minute, with the query seam's heal never reached. The writer heals the same way."""
    index.close()
    image = bytearray(index.path.read_bytes())
    assert len(image) > 4096                        # more than the header page to damage
    image[4096:] = b"\xa5" * (len(image) - 4096)    # every page but the first
    index.path.write_bytes(bytes(image))

    stats = index.refresh()                         # rebuilds instead of raising
    assert stats["pending"] == 0 and stats["indexed"] == stats["files"]
    assert index.search("zeppelin")


def test_a_discard_leaves_no_writer_on_the_unlinked_file(server, index, monkeypatch):
    """Discarding closed the writer and unlinked the files under TWO acquisitions of the lock.
    The maintainer, waiting on it, could take the gap: its refresh reopened the writer on the
    old file, the unlink then removed that file from under it, and every later pass indexed
    into an inode nothing could read — search answered empty until a restart. Simulated
    deterministically: the waiting refresh runs exactly in that gap."""
    real_close = index.close

    def close_then_the_maintainer_refreshes():
        real_close()
        index.refresh()

    monkeypatch.setattr(index, "close", close_then_the_maintainer_refreshes)
    index._discard_cache()
    monkeypatch.undo()

    assert not index.path.exists()                  # the cache really was thrown away…
    index.refresh()
    assert index.search("zeppelin")                 # …and the rebuild is the one search reads


def test_a_query_never_queues_behind_the_maintainers_pass(server, index):
    """The maintainer holds the writer for up to its 15 s budget a pass, and the query-time
    top-up took the same lock — so a search typed during a pass waited it out before it even
    looked. The query reads the index as it stands instead (WAL readers never wait on the
    writer) and says a refresh is running."""
    import time

    with index._lock:                                  # the maintainer, mid-pass
        t0 = time.monotonic()
        stats = index.refresh(budget_s=2.0, wait=False)
        assert time.monotonic() - t0 < 1.0
        assert stats["refreshing"] is True and stats["indexed"] == 0
        assert stats["files"] > 0                      # the last finished pass's counts
        assert index.search("zeppelin")
    cold = SearchIndex(server)                         # no pass has finished in this process
    with cold._lock:
        assert cold.refresh(budget_s=2.0, wait=False)["pending"] >= 1   # "may be incomplete"
    cold.close()


def test_budget_bounds_work(server):
    idx = SearchIndex(server)
    stats = idx.refresh(budget_s=0)
    assert stats["indexed"] == 1   # progress guarantee: exactly one file per zero-budget pass
    assert stats["pending"] == stats["files"] - 1 > 0
    idx.refresh()   # a later unbounded pass finishes the backlog
    assert idx.refresh()["pending"] == 0
    idx.close()


def test_newest_runs_index_first(server):
    idx = SearchIndex(server)
    idx.refresh(budget_s=0)   # exactly one file: the newest run's transcript wins the sort
    assert idx.search("seventeen")        # conversation run 20260702-100000 (the newest)
    assert idx.search("zeppelin") == []   # routine-level backlog still pending
    idx.close()


def test_a_shut_down_index_opens_no_connection_behind_the_close(server):
    """The lifespan cancels the maintainer, but a refresh already running in its worker thread
    keeps going; opening a connection after the close would leave one nobody ever closes."""
    idx = SearchIndex(server)
    idx.refresh(budget_s=0)
    idx.shutdown()
    with pytest.raises(RuntimeError, match="shut down"):
        idx.refresh()
    assert idx._conn is None


def test_query_injection_safe(index):
    for q in ("foo-bar", '"unbalanced', "NEAR(", "a AND", "(((broken", 'quote"in"middle'):
        assert isinstance(index.search(q), list)   # never a 500-shaped exception
    for q in ("   ", "((()))", "*"):   # nothing searchable survives → the API's clean 400
        with pytest.raises(ValueError):
            index.search(q)


def test_escape_query():
    assert _escape_query("foo-bar baz*") == '"foo-bar" "baz"*'
    assert _escape_query('say "hi"') == '"say" """hi"""'
    with pytest.raises(ValueError):
        _escape_query("- … !")


def test_fts5_syntax_still_works(index):
    assert index.search('"quantum telemetry"')      # phrase
    assert index.search("telem*")                   # prefix
    assert index.search("quantum OR vaporwave")     # boolean
    assert index.search("probes")                   # porter stemming: matches "the probe"


def test_limit_cap(index):
    from rsched.readmodels.search.index import MAX_LIMIT

    assert len(index.search("the", limit=1)) == 1
    # an absurd limit is CLAMPED to the module cap, never rejected and never honored
    assert len(index.search("the", limit=10_000)) <= MAX_LIMIT
    assert len(index.search("the", limit=0)) == 1   # floor: at least one hit requested


def test_sources_skip_config_and_state(server):
    paths = [str(s.path) for s in iter_sources(server)]
    assert not any(p.endswith(("routine.yaml", "tuning.yaml", "status.json")) for p in paths)
    assert not any("/inbox/" in p or "/state/" in p for p in paths)


def test_extract_tolerates_broken_files(tmp_path, server):
    from rsched.readmodels.search.sources import SourceFile

    missing = SourceFile(tmp_path / "nope.md", "routine", "alpha", kind="ledger")
    assert extract(missing) == []
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert extract(SourceFile(bad, "routine", "alpha", kind="decision")) == []


def test_a_transcript_line_that_is_not_an_event_object_is_skipped(server, index):
    """`read_events` returns whatever JSON a line holds. A line holding a list raised inside
    `extract` — which promises never to raise — and with it EVERY refresh pass, so search
    answered 500 for as long as that run was retained."""
    path = server.routines_home / "alpha" / "runs" / "20260701-120000" / "transcript.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        fh.write("[1, 2]\n" + json.dumps({"ts": "2026-07-01T12:01:00+00:00", "type": "finish",
                                          "payload": {"summary": "the quokka report"}}) + "\n")
    index.refresh()
    _one(index, "quokka", kind="finish")


def test_long_file_chunks_completely(tmp_path, server, index):
    ledger = server.routines_home / "alpha" / "LEDGER.md"
    filler = "\n\n".join(f"### entry {i} — routine housekeeping prose" for i in range(400))
    ledger.write_text(filler + "\n\n### final — the pangolin clause\n", encoding="utf-8")
    index.refresh()
    _one(index, "pangolin", kind="ledger")   # the tail of a >8k-char file is still indexed


# ---- API ---------------------------------------------------------------------------------


@pytest.fixture
def client(tmp_path, make_routine):
    _build_tree(tmp_path, make_routine)
    server = make_test_server(tmp_path, conversations_home=str(tmp_path / "conversations"),
                              background_home=str(tmp_path / "background"))
    with authed_client(server) as c:
        # A query never queues behind the lifespan maintainer's pass (it answers from the index
        # as it stands), so these route tests wait for that first pass here — what they pin is
        # the route over a built index, not which of two threads wins the start.
        c.app.state.search.refresh()
        yield c


def test_api_requires_auth(client):
    bare = TestClient(client.app)
    assert bare.get("/api/search?q=zebra").status_code == 401


def test_api_search_hits(client):
    resp = client.get("/api/search?q=zeppelin")
    assert resp.status_code == 200
    data = resp.json()
    assert data["hits"][0]["slug"] == "alpha"
    assert data["hits"][0]["kind"] == "ledger"
    assert "pending" in data["index"]


def test_api_empty_and_unsearchable_are_400(client):
    assert client.get("/api/search").status_code == 400
    assert client.get("/api/search?q=%20").status_code == 400
    assert client.get("/api/search?q=(((").status_code == 400   # clean 4xx, never a 500


def test_a_busy_index_is_a_503_never_a_syntax_error(client, monkeypatch):
    """Query syntax never escapes `SearchIndex.search` — it is retried escaped, and what is
    still unsearchable is a ValueError (the 400 above). What does escape is a lock or busy
    timeout, which the route reported as "unsupported query syntax": a 400 telling the user
    their words were wrong when the index was merely busy."""
    import sqlite3

    def busy(q, limit=50):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(client.app.state.search, "search", busy)
    resp = client.get("/api/search?q=zeppelin")
    assert resp.status_code == 503, resp.text
    assert "busy" in resp.json()["detail"] and "syntax" not in resp.json()["detail"]


def test_api_limit(client):
    resp = client.get("/api/search?q=the&limit=1")
    assert resp.status_code == 200
    assert len(resp.json()["hits"]) == 1


def test_the_maintainer_survives_a_failed_pass_and_drains_a_backlog_without_the_idle_pause(
        monkeypatch):
    """A pass that raises is retried after the idle pause, a pass that leaves files pending is
    followed at once, and neither ends the loop: only the lifespan's cancel does."""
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
