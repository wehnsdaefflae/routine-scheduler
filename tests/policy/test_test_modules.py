"""How a test is WRITTEN, read off every test module: its docstring is one paragraph, and a
browser test asserts something PRESENT before it asserts an absence."""

from __future__ import annotations

import ast

from tree_index import TESTS, Parsed, over


@over(TESTS)
def _long_docstrings(file: Parsed) -> list[str]:
    if not file.path.name.startswith("test_"):
        return []
    tests = [node for node in file.nodes if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
             and node.name.startswith("test_")]
    return [f"{file.rel}::{getattr(node, 'name', '<module>')}" for node in [file.tree, *tests]
            if "\n\n" in (ast.get_docstring(node) or "").strip()]


def test_test_docstrings_are_one_paragraph():
    """It says what is pinned and why; the story is the commit's."""
    found = [name for names in _long_docstrings().values() for name in names]
    assert not found, f"multi-paragraph test docstrings: {found}"


#: What proves the page rendered: each can only succeed against something that is there.
_PRESENCE = ("expect(", "assert ", "wait_for", ".click(", ".fill(", ".select_option(", ".press(")


def _navigations(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[bool]:
    """For the function's first `goto`, whether an ABSENCE is asserted before any presence —
    empty when it navigates nowhere."""
    body = [ast.unparse(statement) for statement in function.body]
    start = next((i for i, source in enumerate(body) if ".goto(" in source), None)
    if start is None:
        return []
    for later in body[start + 1:]:
        if "to_have_count(0)" in later or "not_to_be_visible" in later:
            return [True]
        if any(sign in later for sign in _PRESENCE):
            break
    return [False]


@over(TESTS)
def _browser_navigations(file: Parsed) -> list[tuple[str, bool]]:
    if not file.rel.startswith("tests/ui/"):
        return []
    return [(f"{file.rel}::{node.name}", absent_first) for node in file.nodes
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            for absent_first in _navigations(node)]


def test_a_browser_test_asserts_presence_before_absence():
    """An absence asserted straight after `goto` passes against a page that has not rendered, so
    it passes with the defect in place. Zero hits is the healthy state, so the floor is on how
    much the scan READ."""
    read = [row for rows in _browser_navigations().values() for row in rows]
    assert len(read) > 150, f"only {len(read)} browser navigations found — did the window break?"
    found = [name for name, absent_first in read if absent_first]
    assert not found, ("assert the control, row or heading it is relative to FIRST:\n  "
                       + "\n  ".join(found))


def test_the_window_opens_at_goto_and_closes_at_the_first_presence():
    source = """
def absent_first(page):
    page.goto(url)
    expect(page.locator(".x")).to_have_count(0)
def present_first(page):
    page.goto(url)
    page.locator("h1").wait_for()
    expect(page.locator(".x")).to_have_count(0)
def nowhere(page):
    expect(page.locator(".x")).to_have_count(0)
"""
    assert [_navigations(function) for function in ast.parse(source).body] == [[True], [False], []]
