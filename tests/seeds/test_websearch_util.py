"""The `websearch` util (`util-seed/utils/websearch`) against a faked search package."""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest

from seed_utils import load_seed_util


@pytest.fixture
def search(monkeypatch, capsys):
    """Run the util with these arguments: `(exit, stdout, stderr, queries)`. `rows` answers every
    query, or, as a dict, only the queries it names."""
    def run(argv: list[str], rows: list[dict] | dict[str, list[dict]] | Exception):
        queries = []

        class Ddgs:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return None

            def text(self, query, **kw):
                queries.append((query, kw))
                if isinstance(rows, Exception):
                    raise rows
                return iter(rows.get(query, []) if isinstance(rows, dict) else rows)

        monkeypatch.setitem(sys.modules, "ddgs", SimpleNamespace(DDGS=Ddgs))
        monkeypatch.setattr(sys, "argv", ["websearch", *argv])
        code = load_seed_util("websearch").main()
        out = capsys.readouterr()
        return code, out.out, out.err, queries
    return run


ROWS = [{"title": " One ", "href": "https://x.test/1", "body": "first"},
        {"title": "no url"}, {"title": "Two", "href": "https://x.test/2", "body": None}]


def test_results_are_printed_as_a_digest_or_as_json(search):
    code, out, _err, queries = search(["cats", "--max", "3", "--region", "de-de"], ROWS)
    assert code == 0
    assert out == "1. One\n   https://x.test/1\n   first\n2. Two\n   https://x.test/2\n   \n"
    assert queries == [("cats", {"region": "de-de", "max_results": 3})]
    code, out, _err, _queries = search(["cats", "--json"], ROWS)
    assert json.loads(out) == [
        {"title": "One", "url": "https://x.test/1", "snippet": "first"},
        {"title": "Two", "url": "https://x.test/2", "snippet": ""}]


def test_bare_words_are_one_query(search):
    """The `websearch` action asks for the most distinctive terms in `args`, one item each."""
    code, _out, _err, queries = search(["routine", "scheduler", "utils"], ROWS)
    assert code == 0
    assert [q for q, _kw in queries] == ["routine scheduler utils"]


def test_spacing_alone_does_not_make_an_answer_relaxed(search):
    code, out, err, queries = search(["  two   words ", "--json"], ROWS)
    assert (code, err, [q for q, _kw in queries]) == (0, "", ["two words"])
    assert "relaxed" not in json.loads(out)[0]


@pytest.mark.parametrize("argv", [[], [" "]])
def test_a_call_without_a_query_exits_2(search, argv):
    with pytest.raises(SystemExit) as stopped:
        search(argv, ROWS)
    assert stopped.value.code == 2


def test_an_answered_query_is_asked_once_and_its_rows_are_not_labelled(search):
    code, out, err, queries = search(["one two three four five", "--json"], ROWS)
    assert (code, err, len(queries)) == (0, "", 1)
    assert set(json.loads(out)[0]) == {"title", "url", "snippet"}


def test_an_unanswered_query_is_relaxed_and_the_answer_says_so_in_the_data(search):
    code, out, err, queries = search(["alpha beta/gamma", "--json"], {"alpha beta gamma": ROWS})
    assert code == 0
    assert [q for q, _kw in queries] == ["alpha beta/gamma", "alpha beta gamma"]
    assert json.loads(out)[0] == {
        "title": "One", "url": "https://x.test/1", "snippet": "first",
        "query_asked": "alpha beta/gamma", "query_used": "alpha beta gamma",
        "relaxed": True, "terms_kept": 1.0, "degraded": False}
    assert err.startswith("note: no results for 'alpha beta/gamma'")
    assert "RELAXED query 'alpha beta gamma' (100% of your terms kept" in err


def test_an_answer_to_a_much_broader_query_is_called_degraded(search):
    asked = "alphabet betamax gamma delta epsilon"
    answers = {"alphabet betamax": ROWS}
    code, out, err, _queries = search([asked, "--json"], answers)
    assert code == 0
    row = json.loads(out)[0]
    assert (row["query_used"], row["terms_kept"], row["degraded"]) == ("alphabet betamax", 0.4,
                                                                       True)
    assert err.startswith("WARNING: DEGRADED RESULT")
    out = search([asked], answers)[1]
    assert out.startswith("[DEGRADED — much broader query] results below answer "
                          f"'alphabet betamax', NOT {asked!r}\n1. One\n")


@pytest.mark.parametrize(("query", "forms"), [
    ("cats", ["cats"]),
    ('"by design" Award/Prize', ['"by design" Award/Prize', "by design Award/Prize",
                                 "by design Award Prize", "design Award Prize",
                                 "Award Prize"]),
    # a capitalised word outlives longer generic ones
    ("Acme profile verification photo identity", [
        "Acme profile verification photo identity", "Acme profile verification identity",
        "Acme verification identity", "Acme verification"]),
])
def test_the_forms_tried_go_from_the_callers_own_to_the_two_strongest_terms(query, forms):
    assert load_seed_util("websearch").relaxed_forms(query) == forms


def test_no_relax_asks_the_exact_query_alone(search):
    code, out, err, queries = search(["alpha beta/gamma", "--no-relax"], [])
    assert (code, out, len(queries)) == (1, "", 1)
    assert err.startswith("error: no results for any of 1 query form(s): ['alpha beta/gamma'].")


def test_no_result_is_a_failure_that_lists_every_form_tried(search):
    code, out, err, _queries = search(["alpha beta/gamma", "--json"], [])
    assert (code, out) == (1, "")
    assert "3 query form(s): ['alpha beta/gamma', 'alpha beta gamma', 'alpha gamma']." in err
    assert "true negative OR a provider refusal" in err


def test_a_failing_search_is_one_line_and_a_failure(search):
    code, out, err, _queries = search(["cats"], OSError("network down"))
    assert (code, out, err.count("\n")) == (1, "", 1)
    assert "(last provider error: network down)" in err
