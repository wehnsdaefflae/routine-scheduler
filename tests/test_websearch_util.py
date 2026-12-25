"""The `websearch` util (`util-seed/utils/websearch`) against a faked search package."""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest

from seed_utils import load_seed_util


@pytest.fixture
def search(monkeypatch, capsys):
    """Run the util with these arguments over these rows: `(exit, stdout, stderr, queries)`."""
    def run(argv: list[str], rows: list[dict] | Exception):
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
                return iter(rows)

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


def test_no_result_is_said(search):
    assert search(["cats"], [])[:2] == (0, "(no results)\n")


def test_a_failing_search_is_one_line_and_a_failure(search):
    code, out, err, _queries = search(["cats"], OSError("network down"))
    assert (code, out, err) == (1, "", "error: network down\n")
