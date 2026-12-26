# /// script
# dependencies = ["ddgs"]
# ///
"""websearch — web search via DuckDuckGo (keyless): a query in, ranked results out.

usage: gu websearch QUERY [--max N] [--region us-en] [--no-relax] [--json]
       Several words are ONE query, quoted or not. 3 DISTINCTIVE TERMS WORK BEST: the provider
       refuses many queries on their COUNT of terms (5 or more), a QUOTED PHRASE or a SLASH.
       When the exact query returns nothing, simpler forms are tried (quotes dropped, slashes
       split, then the 4, 3 and 2 most significant terms) and a stderr note names the form that
       answered; --no-relax turns that off. No result at all is exit 1 and lists every form
       tried, so that a provider's refusal is not mistaken for a true negative.
       A RELAXED answer is labelled in the data: every row gains query_asked, query_used,
       relaxed, terms_kept and degraded. `degraded` (under 60% of your terms kept) means the
       hits are about a WIDER subject and are no true negative for your query.
       For an EXACT PHRASE use an API that honours phrases, such as arXiv's keyless one:
       http://export.arxiv.org/api/query?search_query=all:%22exact+phrase%22&max_results=5
calls: (none)
tags: web, research, search
net: outbound
fs: none
ingests: web

Returns title / url / snippet for the top results. No API key required. With --json emits a
structured list; otherwise a readable digest. Network is needed for a live query; --selftest
runs offline against a fixture."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from typing import Any

FIXTURE = [
    {"title": "Example Result", "href": "https://example.com/a", "body": "A snippet of text."},
    {"title": "Second", "href": "https://example.com/b", "body": "Another snippet."},
]

#: Words that say nothing about a query's subject, English and German.
_STOP_WORDS = {"der", "die", "das", "und", "von", "für", "the", "and", "for", "of", "a", "an",
               "mit", "im", "in", "zu", "des", "dem", "den", "ein", "eine"}
#: The numbers of terms a query is cut down to, in the order tried.
_RELAXED_LENGTHS = (4, 3, 2)
#: Below this share of the asked terms an answer is about a broader subject than the question.
DEGRADED_BELOW = 0.6


def normalize(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The search package's rows as {title, url, snippet}; a row without a URL is dropped."""
    out = []
    for r in raw:
        url = r.get("href") or r.get("url") or ""
        if not url:
            continue
        out.append({"title": (r.get("title") or "").strip(),
                    "url": url,
                    "snippet": (r.get("body") or r.get("snippet") or "").strip()})
    return out


def run(query: str, max_results: int = 8, region: str = "us-en") -> list[dict[str, Any]]:
    """The top results for exactly `query`, best first."""
    from ddgs import DDGS     # here, so --selftest needs no third-party package

    with DDGS() as ddgs:
        raw = list(ddgs.text(query, region=region, max_results=max_results))
    return normalize(raw)


# ----------------------------------------------------------------------- relaxing a query ---

def relaxed_forms(query: str) -> list[str]:
    """`query` and its progressively simpler forms, most faithful first, no form twice."""
    unquoted = query.replace('"', " ").replace("'", " ")
    unslashed = unquoted.replace("/", " ")
    words = [w for w in unslashed.split() if w.lower() not in _STOP_WORDS]
    # A capitalised word is usually a name, the one term that makes the query specific, so it
    # outranks any longer generic word; among the rest the longest is kept.
    ranked = sorted(range(len(words)), key=lambda i: (not words[i][:1].isupper(), -len(words[i])))
    shortened = [" ".join(words[i] for i in sorted(ranked[:n]))
                 for n in _RELAXED_LENGTHS if len(words) > n]
    forms: dict[str, str] = {}
    for form in (query, unquoted, unslashed, *shortened):
        tidy = " ".join(form.split())
        if tidy:
            forms.setdefault(tidy.lower(), tidy)
    return list(forms.values())


def _terms(query: str) -> set[str]:
    bare = (w.lower().strip("\"'()[],.") for w in query.replace("/", " ").split())
    return {w for w in bare if len(w) > 1 and w not in _STOP_WORDS}


def kept_share(asked: str, used: str) -> float:
    """The share of the asked query's significant terms that the form `used` still has."""
    terms = _terms(asked)
    return len(terms & _terms(used)) / len(terms) if terms else 1.0


@dataclass
class Answer:
    """What a search came to: the form that answered, "" when none did, and the forms tried."""

    asked: str
    used: str = ""
    results: list[dict[str, Any]] = field(default_factory=list)
    tried: list[str] = field(default_factory=list)
    last_error: Exception | None = None

    @property
    def relaxed(self) -> bool:
        return self.used != self.asked

    @property
    def share(self) -> float:
        return kept_share(self.asked, self.used)

    @property
    def degraded(self) -> bool:
        return self.relaxed and self.share < DEGRADED_BELOW

    def rows(self) -> list[dict[str, Any]]:
        """The results; those of a relaxed form each say so, because a reader of the JSON sees
        no stderr and would take them for hits on the query it asked."""
        if not self.relaxed:
            return self.results
        label = {"query_asked": self.asked, "query_used": self.used, "relaxed": True,
                 "terms_kept": round(self.share, 2), "degraded": self.degraded}
        return [row | label for row in self.results]


def search(query: str, *, max_results: int, region: str, relax: bool) -> Answer:
    """Ask `query`, then with `relax` its simpler forms, until one has results."""
    answer = Answer(asked=query)
    for form in relaxed_forms(query) if relax else [query]:
        answer.tried.append(form)
        try:
            answer.results = run(form, max_results=max_results, region=region)
        except Exception as exc:     # the provider's refusal is an exception: try a simpler form
            answer.last_error = exc
            continue
        if answer.results:
            answer.used = form
            break
    return answer


# ------------------------------------------------------------------------------ reporting ---

def _no_results(answer: Answer) -> str:
    why = f" (last provider error: {answer.last_error})" if answer.last_error else ""
    return (f"error: no results for any of {len(answer.tried)} query form(s): {answer.tried}{why}"
            ". This may be a true negative OR a provider refusal — the forms tried are "
            "listed so you can tell them apart; 2-4 unquoted terms work best.")


def _relaxed_note(answer: Answer) -> str:
    if answer.degraded:
        return (f"WARNING: DEGRADED RESULT — no results for {answer.asked!r}; these are for "
                f"the much broader query {answer.used!r}, which keeps only {answer.share:.0%} of "
                "your terms. They are about a WIDER subject than you asked about: do NOT read "
                "them as a true negative for your query. Each row carries query_asked / "
                "query_used / degraded. Try 3 of your most distinctive terms, or "
                "--no-relax to see the exact query's own empty result.")
    return (f"note: no results for {answer.asked!r}; these are for the RELAXED query "
            f"{answer.used!r} ({answer.share:.0%} of your terms kept; pass --no-relax to disable)")


def _digest(answer: Answer) -> str:
    lines = [f"{i}. {r['title']}\n   {r['url']}\n   {r['snippet']}"
             for i, r in enumerate(answer.results, 1)]
    if answer.relaxed:
        tag = "DEGRADED — much broader query" if answer.degraded else "relaxed query"
        lines.insert(0, f"[{tag}] results below answer {answer.used!r}, NOT {answer.asked!r}")
    return "\n".join(lines)


def selftest() -> int:
    """What needs no provider; tests/seeds/test_websearch_util.py in the scheduler's repository
    holds the scenarios."""
    results = normalize([*FIXTURE, {"title": "no url"}])
    assert len(results) == 2, results
    assert results[0] == {"title": "Example Result", "url": "https://example.com/a",
                          "snippet": "A snippet of text."}, results[0]
    assert build_parser().parse_args(["three", "bare", "words"]).query == ["three", "bare", "words"]
    assert relaxed_forms("cats") == ["cats"]
    forms = relaxed_forms('"Acme verification" photo/identity')
    assert forms[1:3] == ["Acme verification photo/identity", "Acme verification photo identity"]
    assert forms[-1] == "Acme verification", "the capitalised word outlives the longer ones"
    own = Answer(asked="Acme cats", used="Acme cats", results=results)
    assert own.rows() == results, "an answer to the caller's own query is not labelled"
    broad = Answer(asked="one two three four", used="one two", results=results).rows()[0]
    assert broad == results[0] | {"query_asked": "one two three four", "query_used": "one two",
                                  "relaxed": True, "terms_kept": 0.5, "degraded": True}, broad
    print("selftest: ok", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gu websearch", description="Keyless web search (DuckDuckGo).")
    p.add_argument("query", nargs="*", help="the search query (several words are joined)")
    p.add_argument("--max", type=int, default=8, help="max results (default 8)")
    p.add_argument("--region", default="us-en", help="DDG region (default us-en)")
    p.add_argument("--json", action="store_true", help="structured JSON on stdout")
    p.add_argument("--no-relax", action="store_true",
                   help="do not retry simpler forms of the query; report the exact query's "
                        "empty result as-is")
    p.add_argument("--selftest", action="store_true")
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.selftest:
        return selftest()
    # one space between words, as the forms tried have, or the caller's own query reads as relaxed
    query = " ".join(" ".join(args.query).split())
    if not query:
        parser.error("provide a QUERY")
    answer = search(query, max_results=args.max, region=args.region, relax=not args.no_relax)
    if not answer.results:
        print(_no_results(answer), file=sys.stderr)
        return 1
    if answer.relaxed:
        print(_relaxed_note(answer), file=sys.stderr)
    print(json.dumps(answer.rows(), ensure_ascii=False, indent=2) if args.json
          else _digest(answer))
    return 0


if __name__ == "__main__":
    sys.exit(main())
