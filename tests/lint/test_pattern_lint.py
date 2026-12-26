"""A workflow pattern that breaks its format is named with what is wrong, before a run follows it."""

from pathlib import Path

import pytest

from rsched.library.pyworkflow import parse_py
from rsched.lint.workflows import lint_workflow_py

SEED = Path(__file__).resolve().parents[2] / "library-seed"
RULES = [p.stem for p in (SEED / "rules").glob("*.md")]


def _pattern(*, tags: str = '["a", "b", "c"]', tools: str = "None", imports: str = "") -> str:
    return ('"""x pattern"""\n' + (f"from routine.actions import {imports}\n" if imports else "")
            + 'META = {"name": "X", "slug": "x", "description": "d", "when_to_use": "w",\n'
            f'        "version": 1, "tags": {tags}, "tools": {tools}}}\n'
            'PHASES = ["steady"]\n'
            'DONE_WHEN = ["d1 · main — the thing is recorded"]\n'
            "def main():\n    pass\n")


def _lint(source: str) -> list[str]:
    return lint_workflow_py(source, filename="x.py", rule_slugs=[])


def test_every_defect_of_one_pattern_is_named_at_once():
    bad = ('"""bad pattern"""\n'
           'META = {"name": "X", "slug": "mismatch", "description": "d", "when_to_use": "w",\n'
           '        "version": 1, "includes": ["nope"], "tags": ["a", "b", "c"]}\n')
    text = " | ".join(lint_workflow_py(bad, filename="bad.py", rule_slugs=["ask-policy"]))
    for needle in ("filename does not match", "does not resolve", "no top-level main()", "PHASES"):
        assert needle in text, needle


@pytest.mark.parametrize(("source", "said"), [
    ("x = 1\n", ["META"]),
    ("def (:\n", ["invalid Python"]),
    ('META = {["a"]: 1}\n\ndef main():\n    pass\n', ["META", "plain literal"]),
], ids=["no-meta", "a-syntax-error", "a-literal-python-cannot-hash"])
def test_source_that_is_no_pattern_is_named_not_raised(source, said):
    """`rsched lint`, the Library listing and a draft's repair round all read these messages."""
    problems = _lint(source)
    assert any(all(s in p for s in said) for p in problems), problems


@pytest.mark.parametrize(("tags", "said"), [
    ('["a", "b"]', "at least 3 tags"), ('"not-a-list"', "tags must be a list")])
def test_a_patterns_tags_are_a_list_of_three_or_more(tags, said):
    assert any(said in p for p in _lint(_pattern(tags=tags)))
    assert _lint(_pattern()) == []


def test_a_tools_allowlist_names_real_action_kinds_in_a_list():
    """A misspelled kind would allow nothing at run time. The good list is read off the pattern's own
    action imports, which the allowlist has to cover."""
    source = (SEED / "workflows" / "general-task.py").read_text()
    assert '"tools": None,' in source

    def linted(tools: str) -> list[str]:
        return lint_workflow_py(source.replace('"tools": None,', f'"tools": {tools},', 1),
                                filename="general-task.py", rule_slugs=RULES)

    assert linted(repr(list(parse_py(source)["action_imports"]))) == []
    assert any("unknown action kind" in p and "reed_file" in p
               for p in linted('["read_file", "reed_file"]'))
    assert any("tools must be a list" in p for p in linted('"read_file"'))


def test_an_action_the_allowlist_excludes_may_not_be_imported():
    """The run's schema is narrowed to the allowlist, so an imported kind outside it is prose about a
    channel the run cannot emit. `finish` is always there, and no allowlist allows every kind."""
    imports = "read_file, write_util, finish"
    stray = _lint(_pattern(imports=imports, tools='["read_file", "finish"]'))
    assert any("write_util" in p and "tools: excludes" in p for p in stray)
    assert _lint(_pattern(imports=imports, tools='["read_file", "write_util"]')) == []
    assert _lint(_pattern(imports=imports)) == []
