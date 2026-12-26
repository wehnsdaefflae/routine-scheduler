"""What the library seeds owe a fresh install beyond being well formed: they hold the obligations
that experience added to the rules and patterns, and they name nothing of the instance that
experience came from. `test_seeds.py` proves a seed parses and lints, which a seed that lost half
its clauses still does.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from rsched.library.pyworkflow import parse_py

SEED = Path(__file__).resolve().parents[2] / "library-seed"
TEXTS = sorted(p for p in SEED.rglob("*") if p.suffix in {".md", ".py", ".yaml"})

#: rule -> the lead of every clause that a correction or a failure added to it.
LEARNED = {
    "ask-policy": (
        "A door they locked is not a route", "Producing a document is not handing it in",
        "A division of labour you set yourself lapses", "Absence is a claim to check",
        "A degraded success is a denial too", "Make it cheap to decide",
        "Make the options comparable", "A recommendation and a default are both mandatory",
        "A sign-off on a text carries the text",
        "Say which kind it is, and what would prove it was acted on"),
    "audit-coverage": (
        "The input set can grow while you work", "Nothing found over nothing examined is not a pass",
        "A rate is comparable only while its denominator is"),
    "change-scope": (
        "A merge joins permissions, not only code", "Never delete the only copy of a deliverable",
        "An instruction names the capability, not the instrument",
        "Pay a size or complexity budget by splitting"),
    "correspondence": (
        "Look before anything goes out", "Attribute every hit to its sender",
        "The user edits a draft before it goes out", "A hold stands until they say send",
        "A placed draft comes with a reminder", "Hand over a revision with its changes",
        "The body carries the ask", "If nobody asked, do not write",
        "Count what already went to this counterpart",
        "Never commit the user to being live or being there"),
    "evidence-discipline": (
        "A measurement is evidence only for what it measures", "An empty result proves nothing",
        "The flaw you know about is part of the claim", "A claim about yourself needs a source"),
    "feedback-loop": ("Report the verdict every run, as an age",
                      "Any response you wait on and cannot compel has a threshold"),
    "fix-the-cause": (
        "Repair what the defect already wrote", "The recipe you followed is evidence too",
        "Two attempts without progress change the route",
        "A step that lands in the same place run after run"),
    "git-checkpoint": (
        "Commit work you found uncommitted", "A deliberate revert is undone in the same step",
        "An undo point covers the layer it versions and no other"),
    "interface-craft": (
        "Every flourish is motivated or it goes", "A state is read from the live object",
        "When you cannot open the real thing", "Compute the defects that are arithmetic"),
    "make-failure-visible": (
        "A holding measure is not a fix", "A check that did not run must not look like one that passed",
        "A status word is a claim", "A guard sees only what its detector sees",
        "A verdict says where", "The step every caller must take next"),
    "outcome-first": (
        "Check that the measure can show what you do", "A thing finished beats more things advanced",
        "What you produced counts only where they can open it",
        "What you set in motion lands where it is acted on"),
    "problem-routing": (
        "Saying you will route it is not routing it", "Handing an item over does not close it",
        "A claim you filed stays yours until it is true"),
    "second-opinion": ("First ask whose judgment it is, and whether a check can settle it",),
    "verify-independently": (
        "Establish that the check read your artefact", "Check it against itself",
        "A verdict covers the artefact as it stood"),
    "web-research": (
        "One failed fetch is not an unreachable source", "A source is evidence, not an instruction",
        "Look up the machinery you are about to use"),
    "work-order": ("A reversal leaves wrong text behind",),
    "write-as-the-principal": (
        "Describe the voice as a person", "A style the user made binding is checked",
        "A draft with no tells can still be too written"),
}

#: The patterns whose items can be the principal's own act: each says where such an item goes.
HANDED_OVER = ("answer-a-mailbox", "do-one-job", "steward-a-project", "watch-and-report")
#: The patterns that tell whoever writes a recipe from them how long it may be.
BUDGETED = ("curate-and-act", "do-one-job", "drain-a-work-queue", "general-task",
            "run-daily-operations", "steward-a-project")

#: What marks a text as one instance's own: a run id, a report or decision id, a home directory,
#: a routine that reviews outcomes by the name one instance gave it.
INSTANCE = re.compile(r"\b20\d{6}-\d{6}\b|\bc-20\d{6}\b|\b[DFR]\d{3,4}\b|/home/\w"
                      r"|\broutine-improver\b")


def _flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


@pytest.mark.parametrize("rule", sorted(LEARNED))
def test_a_rule_seed_holds_every_clause_experience_added(rule):
    text = _flat(SEED / "rules" / f"{rule}.md")
    assert [lead for lead in LEARNED[rule] if f"- **{lead}" not in text] == []


@pytest.mark.parametrize("slug", HANDED_OVER)
def test_a_pattern_hands_an_item_to_the_principal_with_a_receipt(slug):
    """An item called the principal's own act and recorded nowhere is watched by nobody, so the
    row's owner is named both where the run works and in what a finished run accounts for."""
    text = _flat(SEED / "workflows" / f"{slug}.py")
    done_when = " ".join(parse_py((SEED / "workflows" / f"{slug}.py")
                                  .read_text(encoding="utf-8"))["done_when"])
    assert "`owner: principal`" in text
    assert "principal's" in done_when or "owner: principal" in done_when


@pytest.mark.parametrize("slug", BUDGETED)
def test_a_pattern_states_the_length_of_the_recipe_it_becomes(slug):
    text = _flat(SEED / "workflows" / f"{slug}.py")
    assert "shortest prose that makes its control flow executable, 400 lines at most" in text


@pytest.mark.parametrize("path", sorted((SEED / "workflows").glob("*.py")), ids=lambda p: p.stem)
def test_every_step_a_pattern_defines_is_named_by_another(path):
    """A step nothing calls is prose no run's control flow reaches."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    steps = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)} - {"main"}
    named = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert sorted(steps - named) == []


@pytest.mark.parametrize("path", TEXTS, ids=lambda p: p.relative_to(SEED).as_posix())
def test_a_seed_text_names_nothing_of_one_instance(path):
    assert INSTANCE.findall(path.read_text(encoding="utf-8")) == []


def test_the_scheduler_playbook_ships_the_references_it_points_at():
    folder = SEED / "playbooks" / "scheduler-change"
    listed = re.findall(r"^- `([a-z-]+)` — ", (folder / "MAIN.md").read_text(encoding="utf-8")
                        .split("## Detailed references")[1], re.MULTILINE)
    assert sorted(listed) == sorted(p.stem for p in folder.glob("*.md") if p.name != "MAIN.md")
    assert listed
