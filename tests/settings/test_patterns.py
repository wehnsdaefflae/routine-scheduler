"""The library's settings patterns: files that are created and never overwritten, listed whatever state
one of them is in, and never a way to a credential store. The shipped ones are sound."""

from __future__ import annotations

import pytest
import yaml

from pattern_seeds import SEED, seed_patterns
from rsched.config.base import DEFAULT_BUDGETS
from rsched.library import docs
from rsched.library import patterns as pattern_files
from rsched.library.workflows import list_workflows
from rsched.lint.library import lint_patterns
from rsched.permissions.capabilities import floor_capabilities
from rsched.permissions.declarations import read_library_requires
from rsched.permissions.fsroots import GUARDED_ROOT_REASON
from rsched.settings import fields, patterns

DOC = {"title": "Watcher", "summary": "watches things", "workflow": "watch-and-digest",
       "settings": {"rules": ["ask-policy"], "keep_runs": 20}}


def _write(library, name: str, text: str) -> None:
    """A pattern file as a person's editor leaves it."""
    pattern_files.home(library).mkdir(parents=True, exist_ok=True)
    (pattern_files.home(library) / name).write_text(text, encoding="utf-8")


def test_a_pattern_is_created_once_and_never_overwritten(tmp_path):
    """Its followers read it by name, so a second one of that name would change them all."""
    library = tmp_path / "library"               # which has no folder for patterns yet
    stored = patterns.create(library, "watcher", DOC)
    assert stored["settings"]["keep_runs"] == 20 and stored["problems"] == []
    with pytest.raises(FileExistsError):
        patterns.create(library, "watcher", {**DOC, "title": "Another"})
    patterns.create(library, "second", {**DOC, "title": "Second"})
    assert sorted(p["title"] for p in patterns.list_all(library)) == ["Second", "Watcher"]
    assert pattern_files.delete(library, "watcher")
    assert patterns.read(library, "watcher") is None


@pytest.mark.parametrize(("change", "why"), [
    ({"title": ""}, "title is required"), ({"settings": {}}, "at least one field"),
    ({"settings": {"name": "mine"}}, "a routine's own name"),
    ({"settings": {"nope": 1}}, "nope: not a setting"),
    ({"asks": [{"field": "nope", "question": "?"}]}, "needs a known field"),
])
def test_an_unsound_pattern_is_refused(tmp_path, change, why):
    with pytest.raises(ValueError, match=why):
        patterns.create(tmp_path, "watcher", {**DOC, **change})
    assert patterns.list_all(tmp_path) == []


def test_a_file_that_is_no_pattern_is_named_by_lint_and_breaks_no_listing(tmp_path):
    """One merge conflict would otherwise take down every routine's settings page, the library
    and lint itself; left out of all of them in silence, nobody would mend it."""
    patterns.create(tmp_path, "watcher", DOC)
    _write(tmp_path, "broken.yaml", "title: [unclosed\n")
    _write(tmp_path, "listy.yaml", "- a\n- b\n")
    _write(tmp_path, "Bad Name.yaml", "title: t\n")
    assert [p["slug"] for p in patterns.list_all(tmp_path)] == ["watcher"]
    assert patterns.read(tmp_path, "broken") is None
    found = lint_patterns(tmp_path, ["ask-policy"], [])
    assert "invalid YAML" in found["patterns/broken.yaml"][0]
    assert "a pattern is a mapping" in found["patterns/listy.yaml"][0]
    assert "kebab-case" in found["patterns/Bad Name.yaml"][0]


@pytest.mark.parametrize(("change", "problem"), [
    ({"settings": ["keep_runs"]}, "settings must name at least one field"),
    ({"asks": 3}, "asks must be a list"),
])
def test_a_pattern_with_the_wrong_shape_under_a_key_is_listed_with_its_problem(
        tmp_path, change, problem):
    _write(tmp_path, "odd.yaml", yaml.safe_dump({**DOC, **change}))
    (row,) = patterns.list_all(tmp_path)
    assert row["problems"] == [problem] and not row[next(iter(change))]


def test_a_pattern_never_grants_a_credential_store(tmp_path):
    """Creation copies its folders into a new routine past the guard that refuses one by hand. So
    one naming a store cannot be made, lint reports the file, and creation leaves the root out."""
    risky = {"fs_read_roots": ["~/.ssh", "~/notes"], "fs_write_roots": ["~/.credentials/x"]}
    with pytest.raises(ValueError, match="credential store"):
        patterns.create(tmp_path, "auditor", {**DOC, "settings": risky})
    _write(tmp_path, "auditor.yaml", yaml.safe_dump({**DOC, "settings": risky}))
    found = lint_patterns(tmp_path, [], [])["patterns/auditor.yaml"]
    assert [f for f in found if "credential store" in f] == [
        f"patterns/auditor.yaml: settings.fs_read_roots: ~/.ssh {GUARDED_ROOT_REASON}",
        f"patterns/auditor.yaml: settings.fs_write_roots: ~/.credentials/x {GUARDED_ROOT_REASON}"]
    given = fields.routine_yaml(patterns.read(tmp_path, "auditor")["settings"], tz="UTC")
    assert (given["fs_read_roots"], given["fs_write_roots"]) == (["~/notes"], [])


def test_a_routine_yaml_that_does_not_parse_follows_nothing(tmp_path):
    for slug, text in (("good", "pattern: watcher\n"), ("bad", "pattern: [watcher\n")):
        (tmp_path / slug).mkdir()
        (tmp_path / slug / "routine.yaml").write_text(text, encoding="utf-8")
    assert pattern_files.followers(tmp_path, "watcher") == ["good"]


# ---- the shipped ones ------------------------------------------------------------------------

@pytest.fixture(params=seed_patterns(), ids=lambda p: p["slug"])
def shipped(request):
    return request.param


def test_the_library_ships_a_dozen_patterns():
    """One that failed to parse would otherwise just be missing from the tests below."""
    assert len(seed_patterns()) == 12


def test_a_shipped_pattern_is_sound_and_governs_every_setting(shipped):
    """One it leaves out is a setting nobody can see a routine depart from."""
    assert shipped["problems"] == []
    assert set(shipped["settings"]) == set(fields.GOVERNABLE)
    assert set(shipped["settings"]["budgets"]) == set(DEFAULT_BUDGETS)


def test_a_shipped_pattern_names_only_what_the_library_ships(shipped):
    settings = shipped["settings"]
    assert set(settings["rules"]) <= set(docs.slugs(SEED / "rules"))
    assert set(settings["permissions"]) <= set(docs.slugs(SEED / "permissions"))
    assert shipped["workflow"] in {w["slug"] for w in list_workflows(SEED)}
    assert {ask["field"] for ask in shipped["asks"]} <= set(fields.GOVERNABLE)


def test_a_shipped_patterns_capabilities_survive_its_own_permissions(shipped):
    """A capability the save's floor took away would make a routine read as departing from its
    pattern the moment it followed it."""
    settings = shipped["settings"]
    floored = floor_capabilities(settings["permissions"],
                                 read_library_requires(SEED / "permissions"),
                                 dict(settings["capabilities"]))
    assert fields.equal("capabilities", floored, settings["capabilities"])
