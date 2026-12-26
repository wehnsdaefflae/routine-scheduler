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
TEXTS = sorted(p for p in SEED.rglob("*") if p.suffix in {".md", ".py", ".yaml", ".json"})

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
    "before-you-send": (
        "Look in the user's outbox first", "Ask whether it has gone out at all",
        "The answer is a sender, not a yes", "Record a message you held back as held",
        "A message the transport refused was not sent", "If nobody asked, do not write",
        "The user is never the counterpart", "Count what already went to this counterpart"),
    "change-scope": (
        "A merge joins permissions, not only code", "Never delete the only copy of a deliverable",
        "An instruction names the capability, not the instrument",
        "Pay a size or complexity budget by splitting"),
    "conclusion-scepticism": (
        "Name what would prove you wrong", "One failure is not a diagnosis",
        "When nothing recorded separates the rivals, build the observation",
        "Go back to what the numbers were derived from", "Doubt what you inherited",
        "A limit you concluded a moment ago is inherited too", "Suspect agreement most",
        "Say what you tried to break", "A conclusion already published is still yours",
        "Changing your mind on evidence is the cheap outcome"),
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
    "open-threads": (
        "A placed draft comes with a reminder", "Write the reminder for what the user has to do",
        "Keep the index in the record", "A question you put to the user is an open thread too",
        "Reply inside the thread", "Read every channel", "Give silence a deadline",
        "Chase once", "Some silences are answers", "A relationship belongs to its owner"),
    "outcome-first": (
        "Check that the measure can show what you do", "A thing finished beats more things advanced",
        "What you produced counts only where they can open it",
        "What you set in motion lands where it is acted on"),
    "outgoing-draft": (
        "Every outgoing message reaches the user as an editable draft first",
        "Presented means they can read and change the actual words",
        "Derive what you present from your outbound record", "A hold stands until they say send",
        "A draft placed where they revise is the finished delivery",
        "Hand over a revision with its changes", "The body carries the ask",
        "A question to the user never lives only in a document",
        "A document that goes out is typeset",
        "Never commit the user to being live or being there",
        "Offer no date they have not given you"),
    "problem-routing": (
        "Saying you will route it is not routing it", "Handing an item over does not close it",
        "A claim you filed stays yours until it is true"),
    "resource-economy": (
        "Measure on a slice", "Filter cheap, compute dear", "Heuristic first",
        "A step that can outlive its window is resumable", "Cache what was expensive",
        "A repeated failure is a design signal", "Match the tool to the size",
        "A question that is a classification deserves a classifier",
        "Read a typed verdict for what it can say", "Bound what you pull into context",
        "Chain the predictable steps", "Keep the chained steps separable",
        "Economize on the path, never on the proof"),
    "scam-tarpit": (
        "Establish the scam reading first", "The objective changes", "Expose nothing real",
        "A particular you invent is still a particular", "The tarpit widens no authority"),
    "scope-of-a-go": (
        "Compare what the command would destroy", "A gate built for a person to confirm is theirs",
        "Prepare everything up to the irreversible step", "Restoring a shared resource is yours",
        "An approval ages with its facts", "A go you will act on in a later run"),
    "second-opinion": ("First ask whose judgment it is, and whether a check can settle it",),
    "text-for-its-reader": (
        "The language means its own orthography", "Learn the voice from what they approved",
        "Claim only the checks you ran", "State the user's interest, never a commitment",
        "Nothing points back into the user's machine", "Write to the reader you actually have"),
    "unconfirmed-send": (
        "Their not cancelling is the sign-off", "Opt-out, not unannounced",
        "The window can be a deadline or a place", "Everything else about the send still holds",
        "Never commit their time", "The override belongs to the routine, never to the message",
        "Not every outgoing act is a message"),
    "verify-independently": (
        "Establish that the check read your artefact", "Check it against itself",
        "A verdict covers the artefact as it stood"),
    "watch-it-move": (
        "Pin the length before the look", "Drive time explicitly", "Look at several moments",
        "The still that stands in for it", "Everything survives each layer being taken away",
        "A layer you did not hear or see", "Each movement earns its place",
        "Say what you watched"),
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
#: What a rule or a reminder keeps of the correction it came from when only the names were taken
#: out: an ISO date, or the person's words quoted in italics. A playbook has a dated `updated:`.
INCIDENT = re.compile(r'\b20\d\d-\d\d-\d\d\b|(?<!\*)\*["“]')
CONDUCT = [p for p in TEXTS if p.parent.name in {"rules", "reminders"}]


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


@pytest.mark.parametrize("path", CONDUCT, ids=lambda p: p.relative_to(SEED).as_posix())
def test_a_seed_of_conduct_tells_no_incident(path):
    assert INCIDENT.findall(path.read_text(encoding="utf-8")) == []


def test_a_playbook_names_every_reference_it_ships():
    for main in sorted((SEED / "playbooks").glob("*/MAIN.md")):
        shipped = {p.name for p in main.parent.glob("*.md")} - {"MAIN.md"}
        body = main.read_text(encoding="utf-8")
        assert [n for n in sorted(shipped) if Path(n).stem not in body] == [], main.parent.name


def test_the_scheduler_playbook_ships_the_references_it_points_at():
    folder = SEED / "playbooks" / "scheduler-change"
    listed = re.findall(r"^- `([a-z-]+)` — ", (folder / "MAIN.md").read_text(encoding="utf-8")
                        .split("## Detailed references")[1], re.MULTILINE)
    assert sorted(listed) == sorted(p.stem for p in folder.glob("*.md") if p.name != "MAIN.md")
    assert listed
