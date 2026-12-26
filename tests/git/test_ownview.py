"""Nothing a run can write under `.git` decides what an engine-side git executes or where it
pushes (`git/ownview.py`). Every planted command first runs under a plain git — the premise, or a
vector that never fired would prove nothing — and then must not run under the engine's.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from helpers import health_events
from planted_git import bare_origin, planted_command, two_commit_repo
from rsched.git import libgit, ownview
from run_builders import git_in

Run = Callable[..., subprocess.CompletedProcess[str]]


def _plain(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return git_in(repo, *args, check=False)


def _what_the_engine_does(run: Run, repo: Path) -> None:
    """Each git call the engine makes on a repository, through `run`."""
    (repo / "a.txt").write_text("3\n", encoding="utf-8")
    run(repo, "status", "--porcelain")
    run(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    run(repo, "add", "-A", "--", ".")
    run(repo, *libgit.IDENTITY_FLAGS, "commit", "-qm", "the engine's")
    run(repo, *libgit.IDENTITY_FLAGS, "commit", "-qm", "nothing to commit")
    run(repo, "revert", "--no-commit", "HEAD~1")          # a three-way merge of a.txt
    run(repo, "revert", "--quit")
    run(repo, "reset", "--hard", "HEAD")
    run(repo, "log", "--format=%h", "-S", "3", "--", "a.txt")
    run(repo, "show", "--name-only", "--format=", "HEAD")
    run(repo, "rm", "-rq", "--ignore-unmatch", "--", "stages")
    run(repo, "checkout", "HEAD~1", "--", "a.txt", "stages")
    run(repo, "push", "--quiet", "origin", "main")


HOOKS = ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit", "reference-transaction",
         "post-index-change", "post-checkout", "pre-push")


def _hook(name: str):
    def plant(repo: Path, cmd: Path) -> None:
        shutil.copy(cmd, repo / ".git" / "hooks" / name)
        if name == "pre-push":                    # it runs only once a remote has answered
            libgit.set_origin(repo, str(bare_origin(repo.parent, f"{repo.name}-origin")))
    return plant


def _set(*pairs: tuple[str, str], attributes: str = "", attributes_in: str = ".gitattributes"):
    def plant(repo: Path, cmd: Path) -> None:
        for key, value in pairs:
            git_in(repo, "config", key, value.format(cmd=cmd))
        if attributes:
            (repo / attributes_in).write_text(attributes, encoding="utf-8")
    return plant


def _hooks_path(repo: Path, cmd: Path) -> None:
    (repo / "mine").mkdir()
    shutil.copy(cmd, repo / "mine" / "pre-commit")
    git_in(repo, "config", "core.hooksPath", str(repo / "mine"))


def _include(key: str):
    def plant(repo: Path, cmd: Path) -> None:
        (repo / "more").write_text(f"[core]\n\tfsmonitor = {cmd}\n", encoding="utf-8")
        git_in(repo, "config", key, str(repo / "more"))
    return plant


def _worktree_config(repo: Path, cmd: Path) -> None:
    git_in(repo, "config", "extensions.worktreeConfig", "true")
    git_in(repo, "config", "--worktree", "core.fsmonitor", str(cmd))


def _common_dir(repo: Path, cmd: Path) -> None:
    """`.git/commondir` moves the config lookup to a directory of the run's choice."""
    shutil.copytree(repo / ".git", repo / "other")
    git_in(repo, "config", "--file", str(repo / "other" / "config"), "core.fsmonitor", str(cmd))
    (repo / ".git" / "commondir").write_text(str(repo / "other"), encoding="utf-8")


def _nested(gitfile: bool):
    """A repository inside the work tree, already recorded as a gitlink: git starts a git in it,
    which reads ITS config. `gitfile` hides its git dir elsewhere behind a `.git` file."""
    def plant(repo: Path, cmd: Path) -> None:
        sub = two_commit_repo(repo / "stages" / "sub")
        git_in(repo, "add", "-A")
        git_in(repo, "commit", "-qm", "with a nested repository")
        git_in(sub, "config", "filter.e.clean", str(cmd))
        (sub / ".git" / "info" / "attributes").write_text("* filter=e\n", encoding="utf-8")
        (sub / "a.txt").write_text("9\n", encoding="utf-8")    # same size: git must read it
        (repo / ".gitmodules").write_text('[submodule "s"]\n\tpath = stages/sub\n\turl = ./s\n'
                                          "\tignore = none\n", encoding="utf-8")
        if gitfile:
            (sub / ".git").rename(repo.parent / f"{repo.name}-hidden")
            (sub / ".git").write_text(f"gitdir: {repo.parent / f'{repo.name}-hidden'}\n",
                                      encoding="utf-8")
    return plant


VECTORS = {
    **{f"hook {name}": _hook(name) for name in HOOKS},
    "core.hooksPath": _hooks_path,
    "core.fsmonitor": _set(("core.fsmonitor", "{cmd}")),
    "filter.clean by .gitattributes": _set(("filter.e.clean", "{cmd}"), attributes="* filter=e\n"),
    "filter.smudge by .gitattributes": _set(("filter.e.smudge", "{cmd}"),
                                            attributes="* filter=e\n"),
    "filter.process by info/attributes": _set(
        ("filter.e.process", "{cmd}"), attributes="* filter=e\n",
        attributes_in=".git/info/attributes"),
    "diff.textconv": _set(("diff.e.textconv", "{cmd}"), attributes="* diff=e\n"),
    "merge.driver": _set(("merge.e.driver", "{cmd}"), attributes="* merge=e\n"),
    "gpg.program": _set(("commit.gpgSign", "true"), ("gpg.program", "{cmd}")),
    "include.path": _include("include.path"),
    "includeIf": _include("includeIf.gitdir:/**.path"),
    "config.worktree": _worktree_config,
    "commondir": _common_dir,
    "core.sshCommand": _set(("core.sshCommand", "{cmd}"), ("remote.origin.url", "h.invalid:r")),
    "core.gitProxy": _set(("core.gitProxy", "{cmd}"), ("remote.origin.url", "git://h.invalid/r")),
    "ext transport": _set(("protocol.ext.allow", "always"), ("remote.origin.url", "ext::{cmd}")),
    "receivepack": _set(("remote.origin.receivepack", "{cmd}"), ("remote.origin.url", "/nowhere")),
    "nested repository": _nested(gitfile=False),
    "nested repository behind a .git file": _nested(gitfile=True),
}


TRANSPORTS = ("core.sshCommand", "core.gitProxy", "ext transport", "receivepack")


@pytest.mark.parametrize("vector", VECTORS)
def test_a_planted_command_runs_under_plain_git_and_never_under_the_engines(tmp_path, vector):
    ran = {}
    for name, run in (("plain", _plain), ("engine", libgit.git)):
        repo = two_commit_repo(tmp_path / name)
        cmd, marker = planted_command(tmp_path, repo, filters=vector not in TRANSPORTS)
        VECTORS[vector](repo, cmd)
        _what_the_engine_does(run, repo)
        ran[name] = marker.exists()
        if name == "engine":            # and the calls still did their work
            assert libgit.git(repo, "log", "-1", "--format=%s").stdout.strip() == "the engine's"
            assert (repo / "a.txt").read_text(encoding="utf-8") == "2\n"
    assert ran == {"plain": True, "engine": False}


def test_the_programs_a_repository_names_for_a_person_are_not_read(tmp_path, monkeypatch):
    """A pager or an editor starts only at a terminal, which no engine git has, so git is asked
    which it would start; an alias is a command line of the repository's own."""
    for name in ("GIT_PAGER", "PAGER", "GIT_EDITOR", "VISUAL", "EDITOR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TERM", "xterm")
    repo = two_commit_repo(tmp_path / "r")
    cmd, marker = planted_command(tmp_path, repo)
    for key, value in (("core.pager", cmd), ("core.editor", cmd), ("alias.planted", f"!{cmd}")):
        git_in(repo, "config", key, str(value))
    for run, planted in ((_plain, True), (libgit.git, False)):
        named = {run(repo, "var", var).stdout.strip() for var in ("GIT_PAGER", "GIT_EDITOR")}
        assert (named == {str(cmd)}) is planted and (str(cmd) in named) is planted
        assert (run(repo, "planted").returncode == 0) is planted
        assert marker.exists() is planted
        marker.unlink(missing_ok=True)


def test_a_config_changed_between_two_calls_changes_nothing(tmp_path):
    """There is no check that a concurrent jailed process could outrun: the view is made once and
    the repository's config is never consulted, before or after."""
    repo = two_commit_repo(tmp_path / "r")
    cmd, marker = planted_command(tmp_path, repo)
    assert libgit.git(repo, "status", "--porcelain").returncode == 0
    git_in(repo, "config", "core.fsmonitor", str(cmd))
    marker.unlink(missing_ok=True)
    assert libgit.git(repo, "status", "--porcelain").returncode == 0
    assert not marker.exists()


def test_a_directory_shaped_like_a_bare_repository_is_not_opened(tmp_path):
    """HEAD, objects/, refs/ and config straight in a run's directory make it a repository to a
    plain git, config included."""
    repo = two_commit_repo(tmp_path / "r")
    cmd, marker = planted_command(tmp_path, repo)
    shaped = tmp_path / "shaped"
    shutil.copytree(repo / ".git", shaped)
    git_in(shaped, "config", "core.bare", "false")
    git_in(shaped, "config", "core.worktree", str(shaped))
    git_in(shaped, "config", "core.fsmonitor", str(cmd))
    _plain(shaped, "status", "--porcelain")
    assert marker.exists()
    marker.unlink()
    assert libgit.git(shaped, "status", "--porcelain").returncode == 128
    assert not marker.exists()


def test_a_planted_environment_of_the_daemon_is_not_inherited(tmp_path, monkeypatch):
    repo, other = two_commit_repo(tmp_path / "r"), two_commit_repo(tmp_path / "other")
    cmd, marker = planted_command(tmp_path, repo)
    for key, value in {"GIT_DIR": str(other / ".git"), "GIT_INDEX_FILE": str(tmp_path / "ix"),
                       "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.fsmonitor",
                       "GIT_CONFIG_VALUE_0": str(cmd)}.items():
        monkeypatch.setenv(key, value)
    top = libgit.git(repo, "rev-parse", "--show-toplevel").stdout.strip()
    libgit.git(repo, "status", "--porcelain")
    assert top == str(repo.resolve()) and not marker.exists()


def test_the_engines_hooks_directory_holds_that_one_hook():
    """`core.hooksPath` is `deploy/`: a file there named like any other hook would start to run."""
    known = set(HOOKS) | {"pre-merge-commit", "post-merge", "pre-rebase", "post-rewrite",
                          "pre-auto-gc", "push-to-checkout", "sendemail-validate",
                          "applypatch-msg", "pre-applypatch", "post-applypatch",
                          "fsmonitor-watchman", "proc-receive", "pre-receive", "update",
                          "post-receive", "post-update"}
    assert {p.name for p in ownview.HOOKS_DIR.iterdir()} & known == {"post-commit"}
    for script in (ownview.HOOKS_DIR / "post-commit", ownview.GUARD_DIR / "git"):
        assert os.access(script, os.X_OK)


# ---- a `.git` that leads elsewhere ----------------------------------------------------------


def _refused(home: Path, repo: Path, why: str) -> None:
    result = libgit.commit(repo, "x", routines_home=home)
    assert result.failed and why in result.describe()
    [event] = health_events(home, event="commit_failed")
    assert why in event["detail"] and event["routine"] == repo.name


def test_a_git_file_naming_another_repository_is_refused(tmp_path):
    """The engine would commit this tree into that repository. A linked worktree's git dir names
    the worktree back, which only a writer of the main repository can arrange."""
    victim = two_commit_repo(tmp_path / "victim")
    git_in(victim, "worktree", "add", "-q", str(tmp_path / "real-wt"))
    before = git_in(victim, "rev-parse", "main").stdout
    for name, target in (("a", victim / ".git"), ("b", victim / ".git/worktrees/real-wt")):
        run_dir = tmp_path / name
        run_dir.mkdir()
        (run_dir / "mine.txt").write_text("x\n", encoding="utf-8")
        (run_dir / ".git").write_text(f"gitdir: {target}\n", encoding="utf-8")
        _refused(tmp_path / f"home-{name}", run_dir, "no worktree of its repository")
    # a git dir of the run's own making whose `commondir` names the victim
    fake = tmp_path / "c-gitdir"
    shutil.copytree(victim / ".git/worktrees/real-wt", fake)
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / ".git").write_text(f"gitdir: {fake}\n", encoding="utf-8")
    (fake / "commondir").write_text(str(victim / ".git"), encoding="utf-8")
    (fake / "gitdir").write_text(str(tmp_path / "c" / ".git"), encoding="utf-8")
    _refused(tmp_path / "home-c", tmp_path / "c", "no worktree of its repository")
    assert git_in(victim, "rev-parse", "main").stdout == before


@pytest.mark.parametrize("name", ["COMMIT_EDITMSG", "MERGE_MSG", "index", "logs/HEAD", "logs",
                                  "refs/heads", "packed-refs", "rsched-commit.lock"])
def test_a_link_where_git_writes_is_refused_and_its_target_untouched(tmp_path, name):
    """`.git/COMMIT_EDITMSG -> ../routine.yaml`: git writes the message through the link, with the
    rights the run does not have."""
    repo = two_commit_repo(tmp_path / "r")
    sealed = tmp_path / "sealed"
    target = sealed / "routine.yaml"
    sealed.mkdir()
    target.write_text("budgets: {}\n", encoding="utf-8")
    path = repo / ".git" / name
    is_dir = path.is_dir()
    shutil.rmtree(path) if is_dir else path.unlink(missing_ok=True)
    path.symlink_to(sealed if is_dir else target)
    (repo / "a.txt").write_text("3\n", encoding="utf-8")
    _refused(tmp_path / "home", repo, "is a symbolic link")
    assert target.read_text(encoding="utf-8") == "budgets: {}\n"
    assert [p.name for p in sealed.iterdir()] == ["routine.yaml"]


def _link_a_file(path: Path, target: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    path.symlink_to(target)


@pytest.mark.parametrize("name", [
    "logs/refs/remotes/origin/main", "refs/remotes/origin/main", "logs/refs/heads/aside",
    "objects/info/commit-graph", "objects/pack/multi-pack-index", "worktrees/w/logs/HEAD"])
def test_a_link_away_from_the_current_branch_is_refused_too(tmp_path, name):
    """A push writes the remote's ref and log, a gc every log and the commit graph, and a branch
    that is itself a symbolic ref hands the write to another."""
    repo, sealed = two_commit_repo(tmp_path / "r"), tmp_path / "routine.yaml"
    sealed.write_text("budgets: {}\n", encoding="utf-8")
    _link_a_file(repo / ".git" / name, sealed)
    (repo / "a.txt").write_text("3\n", encoding="utf-8")
    _refused(tmp_path / "home", repo, "is a symbolic link")
    assert sealed.read_text(encoding="utf-8") == "budgets: {}\n"


def test_a_symbolic_branch_cannot_aim_the_reflog_at_another_file(tmp_path):
    ran = {}
    for name, run in (("plain", _plain), ("engine", libgit.git)):
        repo, sealed = two_commit_repo(tmp_path / name), tmp_path / f"{name}.yaml"
        sealed.write_text("budgets: {}\n", encoding="utf-8")
        git_in(repo, "branch", "aside")
        git_in(repo, "symbolic-ref", "refs/heads/main", "refs/heads/aside")
        _link_a_file(repo / ".git/logs/refs/heads/aside", sealed)
        run(repo, *libgit.IDENTITY_FLAGS, "commit", "-q", "--allow-empty", "-m", "x")
        ran[name] = sealed.read_text(encoding="utf-8") != "budgets: {}\n"
    assert ran == {"plain": True, "engine": False}


def test_a_multi_step_write_takes_no_lock_through_a_link(tmp_path):
    """The commit lock is a path under `.git`: opening it would create the link's target."""
    repo, target = two_commit_repo(tmp_path / "r"), tmp_path / "made"
    (repo / ".git" / "rsched-commit.lock").symlink_to(target)
    with libgit.writing(repo, routines_home=tmp_path / "home") as writer:
        assert not writer.held
        assert writer.commit("x").failed
    assert not target.exists()


def test_a_pipe_in_place_of_the_config_does_not_hold_the_engine_up(tmp_path):
    repo = two_commit_repo(tmp_path / "r")
    (repo / ".git" / "config").unlink()
    os.mkfifo(repo / ".git" / "config")
    (repo / "a.txt").write_text("3\n", encoding="utf-8")
    assert libgit.commit(repo, "x", routines_home=tmp_path / "home").status == "committed"


def test_a_view_that_cannot_be_made_fails_the_commit_and_raises_nothing(tmp_path, monkeypatch):
    repo, blocked = two_commit_repo(tmp_path / "r"), tmp_path / "file"
    blocked.write_text("", encoding="utf-8")
    monkeypatch.setattr(ownview, "_views_home", lambda: blocked / "views")
    _refused(tmp_path / "home", repo, "cannot be written")


# ---- the view is a whole repository ---------------------------------------------------------


def test_a_run_and_the_engine_see_the_same_history(tmp_path):
    """Commits, reflog, packed refs and a linked worktree's detached HEAD, both ways round."""
    repo = two_commit_repo(tmp_path / "r")
    (repo / "a.txt").write_text("3\n", encoding="utf-8")
    libgit.commit(repo, "engine", routines_home=None)
    assert "engine" in git_in(repo, "reflog").stdout
    git_in(repo, "worktree", "add", "-q", "--detach", str(tmp_path / "wt"))
    (tmp_path / "wt" / "a.txt").write_text("4\n", encoding="utf-8")
    libgit.commit(tmp_path / "wt", "detached", routines_home=None)
    detached = git_in(tmp_path / "wt", "rev-parse", "HEAD").stdout
    assert git_in(tmp_path / "wt", "log", "-1", "--format=%s").stdout.strip() == "detached"
    assert libgit.git(repo, "gc", "-q", "--prune=now").returncode == 0
    assert (repo / ".git" / "packed-refs").is_file()
    assert not (repo / ".git" / "packed-refs").is_symlink()
    git_in(repo, "fsck", "--strict")
    assert git_in(tmp_path / "wt", "show", "-s", "--format=%H", "HEAD").stdout == detached
    git_in(repo, "commit", "-q", "--allow-empty", "-m", "by a run")
    assert libgit.git_log(repo, limit=1)[0]["subject"] == "by a run"
    assert libgit.git(repo, "status", "--porcelain").stdout == ""


def test_a_nested_repository_never_fails_a_commit(tmp_path):
    """A routine may keep a clone in its directory: its pointer is recorded, and work left loose
    inside it is that repository's own business."""
    repo = two_commit_repo(tmp_path / "r")
    sub = two_commit_repo(repo / "clone")
    assert libgit.commit(repo, "with a clone", routines_home=None).status == "committed"
    (sub / "a.txt").write_text("loose\n", encoding="utf-8")
    assert libgit.commit(repo, "again", routines_home=None).status == "clean"
    git_in(sub, "commit", "-qam", "moved on")
    assert libgit.commit(repo, "pointer", routines_home=None).status == "committed"


def test_an_ignore_rule_kept_in_the_repository_still_holds(tmp_path):
    repo = two_commit_repo(tmp_path / "r")
    (repo / ".git" / "info" / "exclude").write_text("private\n", encoding="utf-8")
    (repo / "private").write_text("x\n", encoding="utf-8")
    assert libgit.commit(repo, "x", routines_home=None).status == "clean"


# ---- views nobody needs any more --------------------------------------------------------------


def _origin_of(repo: Path) -> str:
    return libgit.origin_in(ownview.open_view(repo).config)


def test_a_start_drops_the_view_of_a_deleted_repository_and_no_other(tmp_path):
    """A repository created later under the same name must not find the old origin."""
    gone, kept = two_commit_repo(tmp_path / "home" / "gone"), two_commit_repo(tmp_path / "home" / "kept")
    for repo in (gone, kept):
        libgit.set_origin(repo, f"https://example.invalid/{repo.name}.git")
    dropped = ownview.open_view(gone).path
    marker = dropped.parent / "a-file-that-is-no-view"
    marker.write_text("", encoding="utf-8")
    shutil.rmtree(gone)
    ownview.prune()
    assert not dropped.exists() and marker.exists()
    assert _origin_of(kept) == "https://example.invalid/kept.git"


@pytest.mark.parametrize("away", ["home", "contents", "git"])
def test_a_repository_that_may_only_be_out_of_reach_keeps_its_view(tmp_path, away):
    """Its home is gone, or stands empty as an unmounted mount point does, or only its `.git` is
    missing: the operator's origin is still there once the repository is back."""
    home, aside = tmp_path / "home", tmp_path / "aside"
    repo = two_commit_repo(home / "one")
    libgit.set_origin(repo, "https://example.invalid/one.git")
    moved = repo / ".git" if away == "git" else home
    moved.rename(aside)
    if away == "contents":
        home.mkdir()
    ownview.prune()
    if away == "contents":
        home.rmdir()
    aside.rename(moved)
    assert _origin_of(repo) == "https://example.invalid/one.git"


def test_a_view_a_killed_process_left_half_made_goes_and_one_being_made_stays(tmp_path):
    views = ownview.open_view(two_commit_repo(tmp_path / "home" / "one")).path.parent
    old, fresh = views / ".new-old", views / ".new-fresh"
    old.mkdir()
    fresh.mkdir()
    os.utime(old, (0, 0))
    ownview.prune()
    assert not old.exists() and fresh.exists()
