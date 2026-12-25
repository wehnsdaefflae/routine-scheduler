"""A pattern's `CHECKS` reach the stage a generated routine produces them in (D265)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.authoring import decompose
from rsched.endpoints.base import Completion
from rsched.engine.finish import exitchecks
from rsched.library.pyworkflow import parse_py
from rsched.lint.workflows import check_problems, lint_workflow_py

GATE = {"path": "state/gate.json", "check": "written_this_run"}


@pytest.mark.parametrize(("checks", "fragment"), [
    ({"path": "x"}, "must be a list"),
    (["state/gate.json"], "is not a mapping"),
    ([{"path": "state/a.json", "check": "script", "name": "s"}], "is not one of"),
    ([{**GATE, "check": ["state"]}], "is not one of"),
    ([{"path": "/etc/passwd", "check": "written_this_run"}], "relative path"),
    ([{"path": "../other/state.json", "check": "written_this_run"}], "relative path"),
    ([{"path": "state/a.json", "check": "state"}], "names the `key`"),
    ([{**GATE, "equals": "today"}], "has no equals"),
    ([{**GATE, "binding": "yes"}], "true or false"),
])
def test_the_lint_refuses_a_check_no_routine_could_be_born_with(checks, fragment):
    """Every defect is named once, with the CHECKS index it sits at; a `script` check is
    refused because a routine has no scripts of its own at birth."""
    found = check_problems(checks, "p.py")
    assert len(found) == 1 and fragment in found[0], found


def test_a_valid_literal_lints_clean_and_reaches_the_parsed_meta():
    """`parse_py` hands the literal through untouched and the pattern lint calls the judge,
    so a shipped pattern with a bad CHECKS fails `rsched lint` like any other defect."""
    source = ("META = {}\nCHECKS = [" + repr(GATE) + "]\n")
    assert parse_py(source)["checks"] == [GATE]
    assert check_problems([GATE, {**GATE, "check": "state", "key": "scanned",
                                          "equals": "today", "binding": True}], "p.py") == []
    bad = lint_workflow_py("META = {}\nCHECKS = 'state/gate.json'\n", filename="x.py",
                           rule_slugs=[])
    assert "x.py: CHECKS must be a list of check mappings" in bad


def test_a_check_lands_on_the_stage_that_produces_its_path(tmp_path):
    """Joined by the outline's own `outputs` line, never guessed: the producing stage carries
    the check where `exitchecks.declared` reads it, a stage that merely reads the path gets
    nothing, and a stage's own frontmatter survives the merge."""
    outline = [{"name": "scan", "outputs": "state/gate.json and the digest"},
               {"name": "report", "outputs": "the delivered digest"}]
    stages = {"scan": "---\nnote: kept\n---\nScan.\nWrite state/gate.json.",
              "report": "Read state/gate.json.\nDeliver."}
    out = decompose._with_checks(stages, outline, [GATE])
    (tmp_path / "stages").mkdir()
    for name, body in out.items():
        (tmp_path / "stages" / f"{name}.md").write_text(body, encoding="utf-8")
    assert exitchecks.declared(tmp_path, "scan") == [GATE]
    assert exitchecks.declared(tmp_path, "report") == []
    assert "note: kept" in out["scan"] and out["report"] == stages["report"]


def test_the_pipeline_carries_the_checks_and_pins_their_paths(monkeypatch):
    """End to end over the scripted generator: the attached block is in the stage body the
    scaffold writes, and a recipe that dropped the checked path is a failed build (the pin),
    which the caller turns into the verbatim pattern."""
    outline = {"stages": [{"name": "scan", "scope": "s", "inputs": "-",
                           "outputs": "state/gate.json"},
                          {"name": "tell", "scope": "t", "inputs": "-", "outputs": "a note"}]}
    main = ("## Run flow\n\n1. `stages/scan.md`\n2. `stages/tell.md`\n\n## Done when\n\n"
            "- d1 · scan — state/gate.json holds this run's scan\n")
    ref = SimpleNamespace(model="m", effort="", temperature=None, max_tokens=0)

    def run(stage_body):
        answers = iter([outline, {"main": main}, {"body": stage_body}, {"body": "Tell.\nDone."}])
        endpoint = SimpleNamespace(complete=lambda *_a, **_k: Completion(
            parsed=next(answers), text=""))
        return decompose.generate_recipe(lambda: (endpoint, ref), "raw", "task",
                                         pins=["state/gate.json"], done_when=[], never=[],
                                         slug="p", checks=[GATE])[1]

    out = run("Scan the sources.\nWrite state/gate.json.")
    assert out["scan"].startswith("---\noutputs:")
    assert "outputs" not in out["tell"]
    monkeypatch.setattr(decompose, "DECOMPOSE_ATTEMPTS", 1)
    lost = {**outline, "stages": [{**s, "outputs": "-"} for s in outline["stages"]]}
    outline = lost
    main = main.replace("state/gate.json", "the scan")
    with pytest.raises(ValueError, match="pinned deliverable"):
        run("Scan the sources.\nKeep the result.")
