"""What a search finds: every kind of text a routine, a run and a conversation leave, with where it stands;
what is never indexed; and a query that is words before it is syntax."""

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from rsched.config import ServerConfig
from rsched.readmodels.search import SearchIndex
from rsched.readmodels.search.index import MARK_END, MARK_START, MAX_LIMIT, _escape_query
from rsched.readmodels.search.sources import SourceFile, extract, iter_sources
from search_tree import search_tree
from servers import authed_client, make_test_server


@pytest.fixture
def server(tmp_path, make_routine) -> ServerConfig:
    return search_tree(tmp_path, make_routine(slug="alpha"))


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


def test_every_kind_of_text_is_found_with_where_it_stands(index):
    """The home, the routine, the run, the turn and the phase; at every level of the child runs, and
    in a compressed transcript."""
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
    _one(index, "aardvark", kind="say", sub="1/2")
    _one(index, "okapi", run_ts="20260601-110000")
    _one(index, "vaporwave", home="conversation", slug="c-plan", kind="instruction")
    _one(index, "seventeen", home="conversation", kind="finish")


def test_the_engines_own_words_and_the_derived_memory_index_are_left_out(index):
    """Neither is anybody's text."""
    assert index.search("xylophone") == []
    assert index.search("xylograph") == []


def test_configuration_state_and_the_inbox_are_no_source(server):
    """Nothing is searched there."""
    paths = [str(s.path) for s in iter_sources(server)]
    assert not any(p.endswith(("routine.yaml", "tuning.yaml", "status.json")) for p in paths)
    assert not any("/inbox/" in p or "/state/" in p for p in paths)


def test_a_file_that_is_gone_or_broken_holds_no_text(tmp_path, server):
    """It may vanish between the listing and the read."""
    missing = SourceFile(tmp_path / "nope.md", "routine", "alpha", kind="ledger")
    assert extract(missing) == []
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert extract(SourceFile(bad, "routine", "alpha", kind="decision")) == []


def test_a_transcript_line_that_is_not_an_event_object_is_skipped(server, index):
    """One raise there would end every pass, and with it every search, for as long as the run is
    kept."""
    path = server.routines_home / "alpha" / "runs" / "20260701-120000" / "transcript.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        fh.write("[1, 2]\n" + json.dumps({"ts": "2026-07-01T12:01:00+00:00", "type": "finish",
                                          "payload": {"summary": "the quokka report"}}) + "\n")
    index.refresh()
    _one(index, "quokka", kind="finish")


def test_a_long_file_is_indexed_to_its_end(server, index):
    """In pieces."""
    ledger = server.routines_home / "alpha" / "LEDGER.md"
    filler = "\n\n".join(f"### entry {i} — routine housekeeping prose" for i in range(400))
    ledger.write_text(filler + "\n\n### final — the pangolin clause\n", encoding="utf-8")
    index.refresh()
    _one(index, "pangolin", kind="ledger")


@pytest.mark.parametrize("query", ["foo-bar", '"unbalanced', "NEAR(", "a AND", "(((broken",
                                   'quote"in"middle'])
def test_what_is_no_syntax_is_searched_as_words(index, query):
    """A person types words, and they never come back as an error of the query language."""
    assert isinstance(index.search(query), list)


@pytest.mark.parametrize("query", ["   ", "((()))", "*", "- … !"])
def test_a_query_without_a_word_is_refused(index, query):
    """There is nothing to look for."""
    with pytest.raises(ValueError):
        index.search(query)


def test_a_query_is_quoted_word_by_word():
    """A trailing star stays a prefix, and a quote is doubled."""
    assert _escape_query("foo-bar baz*") == '"foo-bar" "baz"*'
    assert _escape_query('say "hi"') == '"say" """hi"""'



def test_a_phrase_a_prefix_and_a_choice_still_work(index):
    """And a word finds its other forms."""
    assert index.search('"quantum telemetry"')      # phrase
    assert index.search("telem*")                   # prefix
    assert index.search("quantum OR vaporwave")     # boolean
    assert index.search("probes")                   # porter stemming: matches "the probe"


def test_the_limit_is_held_between_one_and_the_most(index):
    """An absurd one is clamped and never refused."""
    assert len(index.search("the", limit=1)) == 1
    assert len(index.search("the", limit=10_000)) <= MAX_LIMIT
    assert len(index.search("the", limit=0)) == 1


@pytest.fixture
def client(tmp_path, make_routine):
    """Over a built index: a query does not wait for the first pass, so it is made here."""
    search_tree(tmp_path, make_routine(slug="alpha"))
    server = make_test_server(tmp_path, conversations_home=str(tmp_path / "conversations"),
                              background_home=str(tmp_path / "background"))
    with authed_client(server) as c:
        c.app.state.search.refresh()
        yield c


def test_the_route_serves_the_hits_to_who_is_signed_in(client):
    """With what the index still owes, and as many as were asked for."""
    body = client.get("/api/search?q=zeppelin").json()
    assert (body["hits"][0]["slug"], body["hits"][0]["kind"]) == ("alpha", "ledger")
    assert "pending" in body["index"]
    assert len(client.get("/api/search?q=the&limit=1").json()["hits"]) == 1
    assert TestClient(client.app).get("/api/search?q=zebra").status_code == 401


def test_a_query_without_a_word_is_a_bad_request(client):
    """And no failure of the server's."""
    assert client.get("/api/search").status_code == 400
    assert client.get("/api/search?q=%20").status_code == 400
    assert client.get("/api/search?q=(((").status_code == 400


def test_a_busy_index_is_said_and_not_blamed_on_the_words(client, monkeypatch):
    """Syntax never escapes the search, so what does is a lock."""
    def busy(q, limit=50):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(client.app.state.search, "search", busy)
    resp = client.get("/api/search?q=zeppelin")
    assert resp.status_code == 503, resp.text
    assert "busy" in resp.json()["detail"] and "syntax" not in resp.json()["detail"]
