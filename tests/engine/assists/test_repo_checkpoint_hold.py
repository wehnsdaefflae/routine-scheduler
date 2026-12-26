"""`uncheckpointed-repo-write`, the one check that HOLDS: a write into a git repository whose tree
holds changes no commit can restore is stopped before it runs, once, and nothing else is."""

from __future__ import annotations

import subprocess

import pytest

from assist_builders import TS, assist_rule, grant_write_root, hold_rule
from helpers import prompt_text, server_for
from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events
from scripted_endpoint import finish, write_file


@pytest.fixture
def checkpointed(make_routine):
    """(routine dir, its server, a project directory it may write) under a rule that holds an
    unsaved write."""
    d = make_routine(slug="assistr")
    server = server_for(d)
    assist_rule(server, "git-checkpoint", "pre-action", "uncheckpointed-repo-write",
                "commit a checkpoint before the first edit")
    hold_rule(d, ["git-checkpoint"])
    repo = d.parent.parent / "project"
    repo.mkdir()
    grant_write_root(d, repo)
    return d, server, repo


def _observations(run_dir):
    return [e["payload"] for e in read_events(run_dir / "transcript.jsonl")[0]
            if e["type"] == "observation"]


def test_an_unsaved_repo_write_is_held_and_sending_it_again_proceeds(checkpointed, scripted):
    """The hold says the action did not run and how to go on; the same action sent again is the
    confirmation."""
    d, server, repo = checkpointed
    (repo / ".git").mkdir()              # unreadable to git, so nothing there is known to be saved
    target = repo / "auth.py"            # new: overwriting would meet the grounding gate instead
    seen = []

    def again():
        seen.append(target.exists())
        return write_file(str(target), content="changed")

    ep = scripted([write_file(str(target), content="changed"), again, finish()])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    assert seen == [False], "the held write ran"
    first, second = _observations(run_dir)[:2]
    assert first["kind"] == "assist_hold" and first["assists"] == ["git-checkpoint/m"]
    assert second["kind"] == "write_file" and target.read_text(encoding="utf-8") == "changed"
    shown = prompt_text(ep)
    assert "ACTION HELD — it did NOT run." in shown
    assert "commit a checkpoint before the first edit" in shown
    assert "emit the SAME action again" in shown


def test_a_repo_clean_at_the_runs_first_edit_is_not_held_for_its_second(checkpointed, scripted):
    """HEAD restores what the run found, for the whole run: the run's own first edit must not read
    as somebody's uncommitted work."""
    d, server, repo = checkpointed
    git = ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t"]
    (repo / "README").write_text("r", encoding="utf-8")
    for args in (["init", "-q"], ["add", "README"], ["commit", "-qm", "init"]):
        subprocess.run([*git, *args], check=True)
    scripted([write_file(str(repo / "a.py"), content="a"),
              write_file(str(repo / "b.py"), content="b"), finish()])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    assert [o.get("kind") for o in _observations(run_dir)] == ["write_file", "write_file"]
    assert (repo / "b.py").read_text(encoding="utf-8") == "b"


def test_the_routines_own_directory_is_never_held(checkpointed, scripted):
    """The engine commits the routine's own tree at run end, so it always has an undo point."""
    d, server, _repo = checkpointed
    (d / ".git").mkdir(exist_ok=True)
    ep = scripted([write_file("state/a.txt"), write_file(str(d / "artifacts" / "b.md")), finish()])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    assert "assist_hold" not in [o.get("kind") for o in _observations(run_dir)]
    assert "[RULE" not in prompt_text(ep)


def test_a_held_action_grounds_no_finish(checkpointed, scripted):
    """The guard against a run that claims work it did not do counts actions that RAN."""
    d, server, repo = checkpointed
    (repo / ".git").mkdir()
    scripted([write_file(str(repo / "x.py")), finish(), write_file("state/real.txt"), finish()])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    assert [o.get("kind") for o in _observations(run_dir) if o.get("rejected")] == ["finish"]
