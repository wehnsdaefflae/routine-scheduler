"""Undoing one run, over a real git repository: its deliverable and its recipe edits go back as a new
commit, and what the next run reads stays."""

from __future__ import annotations

from pathlib import Path

import pytest

from rsched.engine.finish.autocommit import autocommit
from rsched.runs import undo
from run_builders import git_in

RUN = "r:20261111-140003"
LATER = "r:20261111-150000"


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "routine"
    for folder in ("state", "artifacts"):
        (repo / folder).mkdir(parents=True)
    git_in(repo, "init", "-q")
    git_in(repo, "config", "user.email", "t@t")
    git_in(repo, "config", "user.name", "t")
    (repo / "main.md").write_text("# recipe v1\n", encoding="utf-8")
    (repo / "state" / "plan.md").write_text("step 1\n", encoding="utf-8")
    _commit(repo, "seed")
    return repo


def _commit(repo: Path, message: str) -> None:
    git_in(repo, "add", "-A")
    git_in(repo, "commit", "-q", "-m", message)


def _run_wrote(repo: Path, run_id: str, *, deliverable: str = "", recipe: str = "",
               state: str = "") -> None:
    """One run's work, committed exactly as the engine's own autocommit commits it."""
    if deliverable:
        (repo / "artifacts" / "report.md").write_text(deliverable, encoding="utf-8")
    if recipe:
        (repo / "main.md").write_text(recipe, encoding="utf-8")
    if state:
        (repo / "state" / "plan.md").write_text(state, encoding="utf-8")
    autocommit(repo, f"{run_id}: ok", routines_home=None, run_id=run_id)


def test_the_runs_deliverable_and_recipe_go_back(repo):
    """A file the run created is gone, not emptied."""
    _run_wrote(repo, RUN, deliverable="the run's output\n", recipe="# recipe v2\n")

    ready = undo.plan(repo, RUN)
    assert ready.ok is True, ready.why
    assert ready.paths == ["artifacts/report.md", "main.md"], ready.paths
    out = undo.undo(repo, RUN)

    assert out["ok"] is True, out["why"]
    assert (repo / "main.md").read_text(encoding="utf-8") == "# recipe v1\n"
    assert not (repo / "artifacts" / "report.md").exists()


def test_state_is_never_reverted(repo):
    """`state/` is the next run's input, not this run's output, so it survives the undo of the
    run that wrote it.
    """
    _run_wrote(repo, RUN, deliverable="out\n", state="step 2 — done by this run\n")

    ready = undo.plan(repo, RUN)
    assert ready.protected == ["state/plan.md"], ready.protected
    assert "state/plan.md" not in ready.paths
    assert undo.undo(repo, RUN)["ok"] is True

    assert (repo / "state" / "plan.md").read_text(encoding="utf-8") == "step 2 — done by this run\n"
    assert not (repo / "artifacts" / "report.md").exists()


def test_a_run_that_only_touched_state_has_nothing_to_undo(repo):
    """Said as such, rather than performed as an empty revert that reports success."""
    _run_wrote(repo, RUN, state="only state\n")
    ready = undo.plan(repo, RUN)
    assert ready.ok is False
    assert "changed only state/ files" in ready.why and "the NEXT run reads" in ready.why
    assert undo.undo(repo, RUN)["ok"] is False


def test_a_later_commit_on_the_same_paths_refuses_the_undo(repo):
    """A revert that silently drops a later edit is worse than no undo. The refusal NAMES it."""
    _run_wrote(repo, RUN, recipe="# recipe v2\n")
    (repo / "main.md").write_text("# recipe v3, edited by hand\n", encoding="utf-8")
    _commit(repo, "operator: fix the recipe by hand")

    ready = undo.plan(repo, RUN)
    assert ready.ok is False
    assert "a later commit has touched the same files" in ready.why
    assert "operator: fix the recipe by hand" in ready.why
    assert undo.undo(repo, RUN)["ok"] is False
    assert (repo / "main.md").read_text(encoding="utf-8") == "# recipe v3, edited by hand\n"


def test_a_later_commit_on_other_paths_does_not_block(repo):
    """The check is per PATH, not per time: an unrelated later commit is not in the way."""
    _run_wrote(repo, RUN, recipe="# recipe v2\n")
    (repo / "artifacts" / "unrelated.md").write_text("someone else's file\n", encoding="utf-8")
    _commit(repo, f"{LATER}: ok")

    assert undo.plan(repo, RUN).ok is True
    assert undo.undo(repo, RUN)["ok"] is True
    assert (repo / "main.md").read_text(encoding="utf-8") == "# recipe v1\n"
    assert (repo / "artifacts" / "unrelated.md").exists()


def test_every_leg_of_a_resumed_run_is_undone(repo):
    """A resumed run commits per leg: undoing only the last would leave it half-undone, a state
    nobody can reason about.
    """
    _run_wrote(repo, RUN, deliverable="leg 1\n")
    _run_wrote(repo, RUN, deliverable="leg 2\n", recipe="# recipe v2\n")

    ready = undo.plan(repo, RUN)
    assert len(ready.commits) == 2, ready.commits
    assert undo.undo(repo, RUN)["ok"] is True
    assert not (repo / "artifacts" / "report.md").exists()
    assert (repo / "main.md").read_text(encoding="utf-8") == "# recipe v1\n"


def test_the_undo_is_a_commit_and_leaves_the_runs_own_history(repo):
    """It reverts and never rewrites: the undo is itself undoable, and nothing already pushed
    has to be forced.
    """
    _run_wrote(repo, RUN, deliverable="out\n")
    before = git_in(repo, "rev-parse", "HEAD").stdout.strip()

    assert undo.undo(repo, RUN)["ok"] is True
    log = git_in(repo, "log", "--format=%s", "-n", "3").stdout.splitlines()
    assert log[0].startswith(f"undo {RUN}:"), log
    assert f"{RUN}: ok" in log[1]
    git_in(repo, "merge-base", "--is-ancestor", before, "HEAD")


def test_an_unversioned_routine_says_so_instead_of_failing(tmp_path):
    plain = tmp_path / "plain"
    (plain / "state").mkdir(parents=True)
    ready = undo.plan(plain, RUN)
    assert ready.ok is False and "not a git repo" in ready.why


def test_a_run_with_no_commit_of_its_own_says_so(repo):
    ready = undo.plan(repo, "r:19990101-000000")
    assert ready.ok is False and "no commit of this repo names" in ready.why


@pytest.mark.parametrize("subject", [f"{RUN}: ok", f"{RUN}: recipe revision (ok)"])
def test_both_autocommit_subjects_are_recognised(repo, subject):
    """A run's id reaches its repository only in the subject of its commit, which has two forms."""
    (repo / "main.md").write_text("# v2\n", encoding="utf-8")
    autocommit(repo, subject, routines_home=None, run_id=RUN)
    assert undo.run_commits(repo, RUN), subject
