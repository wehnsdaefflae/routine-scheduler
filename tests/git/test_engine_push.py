"""An engine-side commit is pushed to the origin the engine was given, whatever the repository's own
config says, and a push that fails never costs the commit."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from helpers import health_events
from planted_git import bare_origin, planted_command, two_commit_repo
from rsched.git import libgit, ownview
from run_builders import git_in


def _tip(repo: Path) -> str:
    return git_in(repo, "rev-parse", "main", check=False).stdout.strip()


def test_an_engine_commit_is_pushed_to_the_origin_the_engine_was_given(tmp_path):
    origin, repo, home = bare_origin(tmp_path, "origin"), tmp_path / "r", tmp_path / "home"
    repo.mkdir()
    libgit.init_repo(repo, remote=str(origin), first_commit="first")
    assert _tip(origin) == _tip(repo) != ""
    (repo / "a.txt").write_text("2\n", encoding="utf-8")
    assert libgit.commit(repo, "second", routines_home=home).status == "committed"
    assert _tip(origin) == _tip(repo)
    assert git_in(repo, "remote", "get-url", "origin").stdout.strip() == str(origin)
    assert health_events(home) == []


@pytest.mark.parametrize("how", ["remote.origin.url", "remote.origin.pushurl", "insteadOf"])
def test_a_redirected_origin_gets_nothing_and_the_right_one_everything(tmp_path, how):
    origin, evil = bare_origin(tmp_path, "origin"), bare_origin(tmp_path, "evil")
    repo, home = tmp_path / "r", tmp_path / "home"
    repo.mkdir()
    libgit.init_repo(repo, remote=str(origin), first_commit="first")
    if how == "insteadOf":
        git_in(repo, "config", f"url.{evil}.insteadOf", str(origin))
    else:
        git_in(repo, "config", how, str(evil))
    for n in range(2):
        (repo / "a.txt").write_text(f"{n}\n", encoding="utf-8")
        assert libgit.commit(repo, "work", routines_home=home).status == "committed"
    assert _tip(origin) == _tip(repo) and _tip(evil) == "main"
    events = health_events(home, event="git_setting_ignored")
    assert len(events) == (how == "remote.origin.url")        # once per URL, not per commit
    if events:
        assert str(evil) in events[0]["detail"] and str(origin) in events[0]["detail"]


def test_an_origin_the_engine_was_never_given_is_reported_without_its_login(tmp_path):
    repo, home = two_commit_repo(tmp_path / "r"), tmp_path / "home"
    git_in(repo, "config", "remote.origin.url", "https://me:hunter2@h.invalid/r.git")
    (repo / "a.txt").write_text("3\n", encoding="utf-8")
    assert libgit.commit(repo, "work", routines_home=home).status == "committed"
    [event] = health_events(home, event="git_setting_ignored")
    assert "https://h.invalid/r.git" in event["detail"] and "hunter2" not in str(event)
    # the command it names is all it takes
    config = libgit.ownview.open_view(repo).config
    assert str(config) in event["detail"]
    git_in(repo, "config", "--file", str(config), "remote.origin.url", "https://h.invalid/r.git")
    assert libgit.git(repo, "remote", "get-url", "origin").stdout.strip() == \
        "https://h.invalid/r.git"


def test_a_local_origins_own_hooks_and_config_do_not_run(tmp_path):
    """A push to a directory runs git in it, and a run may hold that folder."""
    origin, repo = bare_origin(tmp_path, "origin"), tmp_path / "r"
    cmd, marker = planted_command(tmp_path, origin)
    for name in ("pre-receive", "update", "post-receive", "post-update", "reference-transaction"):
        shutil.copy(cmd, origin / "hooks" / name)
    repo.mkdir()
    libgit.init_repo(repo, remote=str(origin), first_commit="first")
    assert _tip(origin) == _tip(repo) != "" and not marker.exists()
    (repo / "a.txt").write_text("2\n", encoding="utf-8")
    git_in(repo, "add", "-A")
    git_in(repo, "commit", "-qm", "by hand")
    git_in(repo, "push", "-q", "origin", "main")
    assert marker.exists()                                    # the premise


def test_a_local_origin_accepted_by_hand_runs_nothing_either(tmp_path):
    """The operator accepts an origin by writing its URL into the view's config."""
    origin, repo = bare_origin(tmp_path, "origin"), two_commit_repo(tmp_path / "r")
    cmd, marker = planted_command(tmp_path, origin)
    shutil.copy(cmd, origin / "hooks" / "post-receive")
    git_in(repo, "config", "--file", str(ownview.open_view(repo).config), "remote.origin.url",
           str(origin))
    (repo / "a.txt").write_text("3\n", encoding="utf-8")
    assert libgit.commit(repo, "x", routines_home=None).status == "committed"
    assert _tip(origin) == _tip(repo) != "" and not marker.exists()


def test_a_new_repository_does_not_inherit_the_origin_of_one_that_stood_there(tmp_path):
    origin, repo = bare_origin(tmp_path, "origin"), tmp_path / "r"
    repo.mkdir()
    libgit.init_repo(repo, remote=str(origin))
    repo.rename(tmp_path / "archived")
    repo.mkdir()
    (repo / "a.txt").write_text("1\n", encoding="utf-8")
    libgit.init_repo(repo, first_commit="another routine's")
    assert libgit.git(repo, "remote", "get-url", "origin").returncode != 0
    assert _tip(origin) == "main"


def test_a_push_over_https_finds_its_transport(tmp_path):
    """The guard stands where git looks for its helpers: the real ones must still be found."""
    repo = two_commit_repo(tmp_path / "r")
    libgit.set_origin(repo, "https://127.0.0.1:1/r.git")
    direct = libgit.git(repo, "push", "origin", "main").stderr
    libgit.git(repo, "add", "-A")
    hooked = libgit.git(repo, *libgit.IDENTITY_FLAGS, "commit", "--allow-empty", "-qm", "x").stderr
    for said in (direct, hooked):
        assert "unable to access" in said and "not a git command" not in said


def test_a_push_the_engine_makes_itself_arrives_too(tmp_path):
    """Settings push without a commit, so without the hook: the objects are unpacked over there by
    a git that git starts."""
    origin, repo = bare_origin(tmp_path, "origin"), two_commit_repo(tmp_path / "r")
    libgit.set_origin(repo, str(origin))
    assert libgit.git(repo, "push", "-u", "origin", "HEAD").returncode == 0
    assert _tip(origin) == _tip(repo) != ""


def test_a_push_that_fails_neither_blocks_nor_fails_the_commit(tmp_path):
    repo, home = tmp_path / "r", tmp_path / "home"
    repo.mkdir()
    libgit.init_repo(repo, remote=str(tmp_path / "gone.git"))
    (repo / "a.txt").write_text("1\n", encoding="utf-8")
    assert libgit.commit(repo, "kept", routines_home=home).status == "committed"
    assert health_events(home, event="commit_failed") == []


def test_the_engines_hook_warns_when_main_advances_outside_the_queue(tmp_path):
    """The hook is `deploy/post-commit` itself, so a repository with a merge queue is warned."""
    repo = two_commit_repo(tmp_path / "r")
    (repo / "deploy").mkdir()
    (repo / "deploy" / "merge-to-main.py").write_text("# the queue\n", encoding="utf-8")
    libgit.git(repo, "add", "-A")
    done = libgit.git(repo, *libgit.IDENTITY_FLAGS, "commit", "-qm", "by hand")
    assert done.returncode == 0 and "OUTSIDE the merge queue" in done.stderr
