"""`rsched lint` reads every directory a library holds, and the library this repository ships passes it."""

import shutil
from pathlib import Path

import pytest

from rsched.lint.documents import lint_permission_text, lint_rule_text
from rsched.lint.library import lint_all

SEED = Path(__file__).resolve().parents[2] / "library-seed"


@pytest.fixture
def library(tmp_path) -> Path:
    home = tmp_path / "libraries"
    shutil.copytree(SEED, home, ignore=shutil.ignore_patterns("__pycache__"))
    return home


def test_the_shipped_library_is_clean():
    """Every kind of document is among the results, so none passes by not being read."""
    results = lint_all(SEED)
    kinds = {name.split("/", 1)[0] for name in results}
    assert {"workflows", "rules", "permissions", "reminders", "playbooks", "patterns"} <= kinds
    assert {name: found for name, found in results.items() if found} == {}


def test_a_malformed_reminder_of_the_library_is_named(library):
    """An id that is not the filename, and a pattern that would hold every action ever taken."""
    (library / "reminders").mkdir(exist_ok=True)
    (library / "reminders" / "rem-wrong.json").write_text(
        '{"id": "rem-other", "regex": ".*", "description": "d"}', encoding="utf-8")
    text = " | ".join(lint_all(library)["reminders/rem-wrong.json"])
    assert "does not match the filename" in text
    assert "matches the EMPTY string" in text


@pytest.mark.parametrize(("tags", "said"), [
    ("[a, b]", "at least 3 tags"), ("nope", "tags must be a list")])
def test_a_rules_tags_are_a_list_of_three_or_more(tags, said):
    text = f"---\ntags: {tags}\n---\n# rule: x — y\n\nbody line one\nbody line two\n"
    assert any(said in p for p in lint_rule_text(text, filename="x.md"))


@pytest.mark.parametrize(("kind", "lint"), [
    ("rule", lint_rule_text), ("permission", lint_permission_text)])
def test_a_rule_or_permission_without_an_effect_sentence_fails(kind, lint):
    """The sentence labels the control that holds the document; its title names only a topic."""
    text = f"---\ntags: [a, b, c]\n---\n# {kind}: x — y\n\nbody line one\nbody line two\n"
    assert any("needs an effect: block" in p for p in lint(text, filename="x.md"))
