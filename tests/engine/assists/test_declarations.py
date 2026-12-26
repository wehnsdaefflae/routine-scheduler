"""A rule's `assists:` block: what the validator accepts, what it drops with a reason, that every
seed rule's block is valid and used, and how a declaration reaches a library already in use."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from rsched.engine.assists.predicates import PREDICATES
from rsched.library import assists as lib
from rsched.library.assists import normalize_assists
from rsched.library.docs import list_docs
from rsched.library.seed_sync import sync_seed_rule_assists
from rsched.lint.documents import lint_rule_text
from servers import LIBRARY_SEED


def _assist(**over):
    base = {"id": "a1", "moment": "observation", "predicate": "repeated-failure",
            "payload": "remind", "line": "change route after the second failure"}
    return [{**base, **over}]


def test_a_well_formed_block_normalizes():
    """Each entry becomes an assist keyed by its rule and its own id."""
    got, problems = normalize_assists(_assist(), rule="fix-the-cause")
    assert problems == []
    assert len(got) == 1
    a = got[0]
    assert a.rule == "fix-the-cause" and a.id == "a1" and a.key == "fix-the-cause/a1"
    assert a.moment == "observation" and a.payload == "remind"


def test_no_block_is_not_a_problem():
    """Most rules declare none."""
    assert normalize_assists(None) == ([], [])


@pytest.mark.parametrize(("over", "fragment"), [
    ({"id": "Not A Slug"}, "kebab-case"),
    ({"moment": "whenever"}, "'moment' must be one of"),
    ({"predicate": "reads-the-models-mind"}, "unknown predicate"),
    ({"payload": "scaffold"}, "is not built"),
    ({"payload": "hold"}, "carries ['remind', 'action'], not 'hold'"),
    ({"moment": "pre-action", "predicate": "uncheckpointed-repo-write"},
     "carries ['hold'], not 'remind'"),
    ({"line": ""}, "operative instruction"),
    ({"line": "x" * (lib.MAX_LINE_CHARS + 1)}, "at most"),
    ({"extra": "key"}, "unknown key"),
])
def test_a_malformed_entry_is_dropped_and_reported(over, fragment):
    """One bad entry never reaches a run, and its author is told what is wrong with it."""
    got, problems = normalize_assists(_assist(**over))
    assert got == []
    assert problems and fragment in problems[0]


def test_a_predicate_answering_a_different_moment_is_refused():
    """A pre-finish question asked at an observation would read a situation that is not
    there."""
    got, problems = normalize_assists(_assist(predicate="rendered-output-unseen"))
    assert got == []
    assert problems and "answers at the 'pre-finish' moment" in problems[0]


def test_the_block_must_be_a_list_and_ids_unique():
    """An assist is addressed by its id, so a second one of the same name is dropped."""
    assert "must be a LIST" in normalize_assists({"id": "a"})[1][0]
    dupe = _assist() + _assist(moment="boundary", predicate="user-corrected")
    got, problems = normalize_assists(dupe)
    assert len(got) == 1 and "duplicate id" in problems[0]


def test_the_rule_linter_rejects_a_bad_block(tmp_path):
    """One call in the rule linter covers every authoring surface: `write_rule`, the
    Library's save, `rsched lint`, and the problems the Library lists per rule."""
    head = ("---\ntags: [a, b, c]\neffect:\n  with: does the thing it is asked to do here\n"
            "  without: does not do the thing it is asked to do\n"
            "  when: the situation the rule governs comes up\n")
    body = "---\n# rule: x — y\n\nbody line one\nbody line two\n"
    bad = head + "assists:\n  - id: a1\n    moment: nowhere\n    predicate: repeated-failure\n"
    problems = lint_rule_text(bad + body, filename="x.md")
    assert any("'moment' must be one of" in p for p in problems)
    good = head + ("assists:\n  - id: a1\n    moment: observation\n"
                   "    predicate: repeated-failure\n    payload: remind\n"
                   "    line: change route after the second failure\n")
    assert lint_rule_text(good + body, filename="x.md") == []


def test_every_seed_declaration_is_valid_and_no_check_is_unused():
    """Every shipped declaration passes the validator, and together they use every
    predicate, moment and payload: a check nothing declares is engine code with no reader."""
    declared = {}
    for path in sorted((LIBRARY_SEED / "rules").glob("*.md")):
        meta = yaml.safe_load(path.read_text(encoding="utf-8").split("---")[1])
        got, problems = normalize_assists(meta.get("assists"), rule=path.stem)
        assert problems == [], (path.stem, problems)
        if got:
            declared[path.stem] = got
    assert set(declared) == {"ask-policy", "fix-the-cause", "problem-routing",
                             "interface-craft", "git-checkpoint", "outcome-first",
                             "evidence-discipline", "decision-record"}
    # every registered predicate is used by a shipped rule — a predicate nothing declares is
    # engine code with no reader
    used = {a.predicate for rule in declared.values() for a in rule}
    assert used == set(PREDICATES)
    # every moment, every payload
    assert {a.moment for rule in declared.values() for a in rule} == set(lib.MOMENTS)
    assert {a.payload for rule in declared.values() for a in rule} == {"remind", "note", "hold"}


def test_only_the_rules_a_routine_holds_contribute(tmp_path):
    """An assist is part of a rule the routine practises: an unheld rule's assists are in
    the library and not in the run."""
    rules = tmp_path / "rules"
    rules.mkdir()
    for slug, moment, pred in (("held", "observation", "repeated-failure"),
                               ("unheld", "boundary", "user-corrected")):
        (rules / f"{slug}.md").write_text(
            f"---\ntags: [a, b, c]\nassists:\n  - id: x\n    moment: {moment}\n"
            f"    predicate: {pred}\n    payload: remind\n    line: a line\n---\n"
            f"# rule: {slug} — s\nbody\n", encoding="utf-8")
    assert [a.rule for a in lib.for_rules(rules, ["held"])] == ["held"]
    assert lib.for_rules(rules, []) == []
    assert {a.rule for a in lib.read_library_assists(rules)} == {"held", "unheld"}


def test_a_rules_row_carries_its_assists(tmp_path):
    """An assist can hold an action or defer a finish for every holder, so a listing of
    rules that omits it describes a different rule."""
    rules = tmp_path / "rules"
    rules.mkdir()
    (rules / "git-checkpoint.md").write_text(
        "---\ntags: [a, b, c]\nassists:\n  - id: m\n    moment: pre-action\n"
        "    predicate: uncheckpointed-repo-write\n    payload: hold\n    line: commit first\n"
        "---\n# rule: git-checkpoint — s\nbody\n", encoding="utf-8")
    (rules / "plain.md").write_text("---\ntags: [a, b, c]\n---\n# rule: plain — s\nbody\n",
                                    encoding="utf-8")
    rows = {d["slug"]: d for d in list_docs(rules)}
    assert rows["plain"]["assists"] == []
    assert rows["git-checkpoint"]["assists"] == [
        {"id": "m", "moment": "pre-action", "payload": "hold",
         "predicate": "uncheckpointed-repo-write", "line": "commit first"}]


#: A seed rule whose declaration the live library under test lacks, and that declaration's id.
RULE = "decision-record"
ASSIST_ID = "when-notes-outgrow-memory"
SEED_TEXT = (LIBRARY_SEED / "rules" / f"{RULE}.md").read_text(encoding="utf-8")


def _library(home: Path, text: str) -> Path:
    """A library holding `RULE` as `text`, without git history."""
    (home / "rules").mkdir(parents=True)
    (home / "rules" / f"{RULE}.md").write_text(text, encoding="utf-8")
    return home


def _ids(home: Path) -> list[str]:
    text = (home / "rules" / f"{RULE}.md").read_text(encoding="utf-8")
    return [a["id"] for a in (yaml.safe_load(text.split("---")[1]) or {}).get("assists") or []]


@pytest.fixture
def seed(tmp_path, monkeypatch):
    """The seed library a boot reads: `RULE` as shipped, declaration included."""
    repo = tmp_path / "repo"
    _library(repo / "library-seed", SEED_TEXT)
    monkeypatch.setattr("rsched.library.seed_sync.repo_root", lambda: repo)


@pytest.fixture
def live(tmp_path, seed):
    """A library in use, git-backed, whose copy of the rule has no `assists:` block — which the
    add-only file sync will never replace."""
    head, rest = SEED_TEXT.split("assists:", 1)
    home = _library(tmp_path / "library", head + "tags:" + rest.split("tags:", 1)[1])
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"],
                 ["add", "-A"], ["commit", "-qm", "seed"]):
        subprocess.run(["git", *args], cwd=home, check=True)
    assert _ids(home) == [], "the live copy under test must start with no declaration"
    return home


def test_a_declaration_reaches_a_live_rule_once(live, tmp_path):
    """The entry-level sync at every boot carries a new declaration into a rule the file sync
    leaves alone, keeps the rest of the document, and finds nothing to do the second time."""
    path = live / "rules" / f"{RULE}.md"
    assert sync_seed_rule_assists(live, routines_home=tmp_path / "routines") == [f"rules/{RULE}.md"]
    assert _ids(live) == [ASSIST_ID]
    after = path.read_text(encoding="utf-8")
    assert "predicate: notes-outgrew-memory" in after
    assert "# rule: decision-record — keep the reasoning the artefacts cannot carry" in after
    assert lint_rule_text(after, filename=path.name) == []
    assert sync_seed_rule_assists(live, routines_home=tmp_path / "routines") == []
    assert path.read_text(encoding="utf-8") == after


@pytest.mark.usefixtures("seed")
def test_an_entry_the_rule_already_declares_is_not_inserted_again(tmp_path):
    """With no git history to show a removal, the comparison against the ids the live rule declares
    is all that stands between a boot and a duplicated entry."""
    home = _library(tmp_path / "library", SEED_TEXT)
    assert sync_seed_rule_assists(home, routines_home=tmp_path / "routines") == []
    assert (home / "rules" / f"{RULE}.md").read_text(encoding="utf-8") == SEED_TEXT
