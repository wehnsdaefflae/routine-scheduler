"""Recipe hygiene (F516): what `recipe_notes` says about a routine's own main.md + stages/,
and the one promise the wiring makes — `rsched validate` PRINTS the findings and never fails
over them. The one exception is a CONTRACT defect (`recipe_errors`), pinned in
tests/test_recipe_contract.py.
"""

from types import SimpleNamespace

from helpers import declare_outcome
from rsched.cli import validate
from rsched.lint.recipelint import recipe_notes

MAIN = """# Test recipe

Run flow:

- `orient` → `stages/orient.md`
- `report` → `stages/report.md`
"""


def _recipe(tmp_path, main: str = MAIN, stages: dict[str, str] | None = None) -> object:
    d = tmp_path / "routines" / "testr"
    (d / "stages").mkdir(parents=True)
    (d / "main.md").write_text(main, encoding="utf-8")
    for name, body in (stages or {"orient": "# Orient\n", "report": "# Report\n"}).items():
        (d / "stages" / f"{name}.md").write_text(body, encoding="utf-8")
    return d


def test_clean_recipe_says_nothing(tmp_path):
    assert recipe_notes(_recipe(tmp_path)) == []


def test_no_main_md_is_not_a_recipe(tmp_path):
    d = tmp_path / "routines" / "conv"
    d.mkdir(parents=True)
    assert recipe_notes(d) == []


def test_frontmatter_that_does_not_parse_is_a_note_not_a_crash(tmp_path):
    """`recipe_notes` never raises — `rsched validate` walks every routine — yet a broken
    frontmatter block raised out of it and stopped the command at the first such recipe. The
    file is judged as written and the broken block named, since the engine reads `tools:` and
    the provenance from it."""
    d = _recipe(tmp_path, "---\nname: [unclosed\n---\n" + MAIN)
    (notes,) = recipe_notes(d)
    assert notes.startswith("main.md: its frontmatter is not valid YAML")


def test_route_to_a_module_that_does_not_exist(tmp_path):
    d = _recipe(tmp_path, MAIN + "\n- `wrap` → `stages/wrap-up.md`\n")
    (notes,) = recipe_notes(d)
    assert "main.md" in notes and "stages/wrap-up.md" in notes and "does not exist" in notes


def test_stage_nothing_routes_to(tmp_path):
    d = _recipe(tmp_path, stages={"orient": "# Orient\n", "report": "# Report\n",
                                  "leftover": "# Leftover\n"})
    (notes,) = recipe_notes(d)
    assert notes.startswith("stages/leftover.md:") and "nothing routes to it" in notes


def test_a_sibling_stage_counts_as_routing(tmp_path):
    # routine-improver's lenses are reached from a sibling stage, never from main.md
    d = _recipe(tmp_path, MAIN + "- `apply` → `stages/apply-lenses.md`\n",
                stages={"orient": "# Orient\n", "report": "# Report\n",
                        "lens-bugfix": "# Lens\n",
                        "apply-lenses": "read `stages/lens-bugfix.md` and follow it\n"})
    assert recipe_notes(d) == []


def test_frontmatter_module_list_does_not_count_as_routing(tmp_path):
    front = "---\nname: Test\nmodules: [orient, report, leftover]\n---\n" + MAIN
    d = _recipe(tmp_path, front, stages={"orient": "# O\n", "report": "# R\n",
                                         "leftover": "# L\n"})
    (notes,) = recipe_notes(d)
    assert "stages/leftover.md" in notes


def test_step_calling_a_script_the_routine_does_not_have(tmp_path):
    d = _recipe(tmp_path, MAIN + "\nRun `scripts/gate.py` before you push.\n")
    (d / "scripts").mkdir()
    (d / "scripts" / "other.py").write_text("# x\n", encoding="utf-8")
    (notes,) = recipe_notes(d)
    assert "scripts/gate.py" in notes and "does not have" in notes

    (d / "scripts" / "gate.py").write_text("# x\n", encoding="utf-8")
    assert recipe_notes(d) == []


def test_a_script_path_without_a_scripts_dir_is_somebody_elses_tree(tmp_path):
    d = _recipe(tmp_path, MAIN + "\nThe project's own `scripts/build.py` renders the site.\n")
    assert recipe_notes(d) == []


def test_step_naming_a_kind_the_capabilities_do_not_enable(tmp_path):
    d = _recipe(tmp_path, MAIN + "\nWhen the work is large, `schedule_run` a follow-up.\n")
    (notes,) = recipe_notes(d)
    assert "`schedule_run`" in notes and "do not enable" in notes
    assert recipe_notes(d, {"actions": ["schedule_run"]}) == []


def test_prose_words_are_not_action_kinds(tmp_path):
    d = _recipe(tmp_path, MAIN + "\nThree things differ from a shell-driven agent: the "
                                 "filter script is refreshed backup-first.\n")
    assert recipe_notes(d) == []


def test_an_edit_that_left_the_old_block_standing(tmp_path):
    old = ("Close every report you received in the SAME run: triage each untargeted row, "
           "chase the ones an owner drained, and keep your own statuses honest before you "
           "finish the run at all.")
    new = ("Close every report you received in the SAME run: triage each untargeted row, "
           "chase the ones an owner drained, and keep your own statuses honest before you "
           "finish the run at last.")
    d = _recipe(tmp_path, f"{MAIN}\n{old}\n\nSomething else entirely.\n\n{new}\n")
    (notes,) = recipe_notes(d)
    assert "say nearly the same thing" in notes and "lines 8 and 12" in notes


def test_a_stage_restating_main_is_the_normal_shape(tmp_path):
    block = ("Read the module for the current state and follow it exactly, one action per "
             "turn, writing the phase line each module ends with before you hand the turn "
             "back to the loop.")
    d = _recipe(tmp_path, f"{MAIN}\n{block}\n",
                stages={"orient": f"# Orient\n\n{block}\n", "report": "# Report\n"})
    assert recipe_notes(d) == []


# ---- the wiring: `rsched validate` reports, and never fails over, a recipe finding --------


def test_validate_reports_the_recipe_and_stays_green(cli_server, make_routine, tmp_path, capsys):
    d = make_routine(slug="testr")
    (d / "stages").mkdir()
    (d / "stages" / "orient.md").write_text("# Orient\n", encoding="utf-8")
    (d / "main.md").write_text(MAIN, encoding="utf-8")   # routes to stages/report.md: absent
    declare_outcome(d)

    assert validate.cmd_validate(SimpleNamespace(routine="testr")) == 0   # a REPORT, not a gate
    out = capsys.readouterr().out
    assert "testr: ok" in out
    assert "NOTE  recipe · main.md: routes to `stages/report.md`" in out


def test_validate_tool_name_note_gives_an_actionable_remedy(
        cli_server, make_routine, tmp_path, capsys):
    """The NOTE still says what to do; since R4230 a recipe the tool-name baseline does not name
    also FAILS the command, because a note with no floor let a fourteenth recipe acquire a tool
    name in silence. The exemption that made the note-only severity right — thirteen recipes
    already breaching — is empty: the fleet measured clean."""
    d = make_routine(slug="testr")
    (d / "main.md").write_text("# Mail\n\nRead Gmail over IMAP with `gu mail list`.\n")
    declare_outcome(d)

    assert validate.cmd_validate(SimpleNamespace(routine="testr")) == 1
    out = capsys.readouterr().out
    assert "NOTE  recipe · main.md: names the tool `mail`" in out
    assert "Rewrite this step to name the capability instead" in out
    assert "retain service/protocol names" in out
    assert "discover the tool from the live catalog" in out
    assert "over the tool-name baseline: 1 findings, 0 allowed" in out


def test_a_recipe_the_baseline_names_keeps_its_note_and_passes(
        cli_server, make_routine, tmp_path, capsys, monkeypatch):
    """The ratchet's other half at the command: an exempt recipe is still REPORTED, and the
    command stays green — which is what kept the check alive while the fleet was breaching."""
    from rsched.lint import toolbaseline

    monkeypatch.setattr(toolbaseline, "BASELINE", {"testr": 1})
    d = make_routine(slug="testr")
    (d / "main.md").write_text("# Mail\n\nRead Gmail over IMAP with `gu mail list`.\n")
    declare_outcome(d)

    assert validate.cmd_validate(SimpleNamespace(routine="testr")) == 0
    out = capsys.readouterr().out
    assert "NOTE  recipe · main.md: names the tool `mail`" in out
    assert "over the tool-name baseline" not in out
