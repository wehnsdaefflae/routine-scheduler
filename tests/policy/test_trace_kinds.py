"""The console's trace instrument, read off the shipped source: it emits exactly the kinds the store
accepts, and what it times is what a reader of the store will take it for. A kind only one side
knows loses its rows with a 200, and a clock in the wrong place files a false number as evidence;
neither fails anything at run time.
"""

from __future__ import annotations

import re

import pytest

from rsched.web.diagnostics import trace_store
from rsched.web.diagnostics.traces import KINDS
from tree_index import static_texts

#: Accepted kinds nothing in `static/` emits, each with its reason.
RESERVED = {"submit": "for form submissions; nothing emits it yet"}


def _emitted() -> set[str]:
    return {kind for text in static_texts(".js").values()
            for kind in re.findall(r"""\btrace\(\s*["']([a-z][a-z0-9-]*)["']""", text)}


def test_the_kinds_emitted_are_the_kinds_accepted():
    """An emitter the allowlist never gained drops its rows in silence, and an accepted kind with
    no producer makes an empty store read as a quiet system."""
    assert _emitted() == set(KINDS) - set(RESERVED)


def _tracer() -> str:
    return static_texts(".js")["data/trace.js"]


def test_a_requests_clock_starts_below_the_token_gate():
    """Above it, the first request of a session would time somebody typing a token."""
    text = static_texts(".js")["data/api.js"]
    start = text.index("async function authedFetch(")
    body = text[start:text.index("\n}\n", start)]
    marks = [body.index("await requestToken("), body.index("performance.now()"),
             body.index("await fetch("), body.rindex("performance.now()")]
    assert marks == sorted(set(marks)), body


@pytest.mark.parametrize(("name", "low", "high"), [
    ("SLOW_REQUEST_MS", 300, 2000),      # over every poll, under what a person waits on
    ("SETTLE_MS", 50, 500),
    ("RENDER_MAX_MS", 1000, 60000),      # a tab resuming must not book its absence
])
def test_each_timing_bound_is_a_named_constant_that_gates_its_row(name, low, high):
    declared = re.search(rf"const {name} = (\d+);", _tracer())
    assert declared, f"{name} is gone"
    assert low <= int(declared[1]) <= high
    assert len(re.findall(rf"\b{name}\b", _tracer())) > 1, f"nothing reads {name}"


def test_the_rows_are_gated_filtered_and_filed_once_per_navigation():
    """A request row keeps the path and never the query string, which can hold what somebody
    typed; a render row is dropped past its ceiling, and its observer disarms before filing, or a
    view that streams would file one per frame."""
    text = _tracer()
    assert "if (ms < SLOW_REQUEST_MS) return;" in text
    assert re.search(r'function endpointOf\(path\) \{\s*return String\(path\)\.split\("\?"\)\[0\]', text)
    assert 'trace("slow", endpointOf(path)' in text
    render = text[text.index("function installRenderTiming"):text.index('trace("render"')]
    assert 'getElementById("view")' in render
    assert "ms > RENDER_MAX_MS) return;" in render
    assert "armed = false;" in render[render.index("setTimeout("):]
    assert re.search(r'addEventListener\("hashchange", \(\) => \{\s*clearTimeout\(quiet\);\s*'
                     r"armed = true;\s*startedAt = performance\.now\(\);", text)


@pytest.mark.parametrize("kind", ["slow", "load", "render"])
def test_a_kind_that_is_a_duration_is_documented_where_the_store_is(kind):
    """Its rows carry `<n>ms` where the others carry prose, and the store's own docstring is what
    their readers are written from."""
    assert f"`{kind}`" in (trace_store.__doc__ or "")
