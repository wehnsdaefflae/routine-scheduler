"""Which `scripts/<name>.py` a recipe mentions is a CALL of the routine's own script, and what is said when
that script is not there."""

from __future__ import annotations

import pytest

from rsched.lint.recipe import recipe_notes
from rsched.scheduling.gates import admit_script


@pytest.fixture
def notes(tmp_path):
    """The notes on a recipe of a routine whose `scripts/` holds exactly `real.py`."""
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "real.py").write_text("print('hi')\n", encoding="utf-8")

    def check(body: str) -> list[str]:
        (tmp_path / "main.md").write_text(body, encoding="utf-8")
        return recipe_notes(tmp_path)

    return check


@pytest.mark.parametrize("body", ["Run scripts/anything.py.",
                                  "The project's own `scripts/build.py` renders the site."])
def test_a_routine_without_a_scripts_dir_is_never_asked(tmp_path, body):
    """Such a path belongs to some project the routine works inside."""
    (tmp_path / "main.md").write_text(body, encoding="utf-8")
    assert recipe_notes(tmp_path) == []


def test_a_call_to_a_script_that_exists_is_silent(notes):
    assert notes("Each pass runs scripts/real.py over the corpus.") == []


@pytest.mark.parametrize("body", ["Each pass runs scripts/absent.py over the corpus.",
                                  "Run `scripts/absent.py` before you push."])
def test_a_call_to_a_script_that_does_not_exist_is_reported(notes, body):
    (note,) = notes(body)
    assert note.startswith("main.md") and "scripts/absent.py" in note and "does not have" in note
    assert "write it, or drop the step that calls it" in note


def test_one_note_per_file_and_name_not_per_mention(notes):
    assert len(notes("scripts/absent.py, then scripts/absent.py again, "
                     "then scripts/absent.py.")) == 1
    two = notes("Run scripts/absent.py and then scripts/missing.py.")
    assert {"absent", "missing"} == {n.split("scripts/")[1].split(".py")[0] for n in two}
    assert len(two) == 2


@pytest.mark.parametrize("body", [
    "ls -1 ~/routines/*/scripts/census.py          # who has one",
    "ls -1 /home/operator/routines/*/scripts/census.py",
    "birthday-planner/scripts/census.py is already taken.",
    "Read ../other/scripts/census.py for the shape.",
    "See routines/grants-radar/scripts/census.py.",
])
def test_a_path_with_a_parent_directory_is_not_this_routines_script(notes, body):
    """A recipe may look at other routines' scripts by design; whatever stands around it, such a
    path is no call of this routine's own."""
    assert notes(body) == []


def test_a_bare_path_is_still_a_call_beside_a_globbed_one(notes):
    (note,) = notes("ls -1 ~/routines/*/scripts/census.py, then run scripts/absent.py here.")
    assert "scripts/absent.py" in note


def test_the_daemons_own_predicate_is_never_demanded(notes):
    """A step that installs the admission script into another routine could not satisfy "write it, or drop
    the step". The name is the daemon's constant; any other is an ordinary script."""
    assert notes(f"Commit scripts/{admit_script.ADMIT}.py to the TARGET, never here.") == []
    assert notes("Run scripts/gate.py as our own checks door.") != []
