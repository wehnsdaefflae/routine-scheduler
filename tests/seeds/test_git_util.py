"""The seeded `git` util (`util-seed/utils/git`): its command line, how it ends a git call, and
the verbs clone, log, restore, inspect and tag. Every call goes in through its `main`.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from git_util_repos import called_git_util, commit, git, install_hook, make_origin, make_repo, write
from rsched.core import paths, procgroup
from rsched.git import libgit
from rsched.utils.header import parse_header


@pytest.fixture
def gu_git(monkeypatch, capsys):
    yield from called_git_util(monkeypatch, capsys)


# ---- the command line -------------------------------------------------------------------------


def test_a_call_naming_no_verb_shows_the_documented_usage(gu_git):
    for argv in ((), ("frobnicate",), ("--help",)):
        answer = gu_git(*argv)
        assert answer.code == 2
        assert "git apply-commits REPO --commit REF" in answer.err


def test_the_documented_verbs_are_the_verbs(gu_git):
    first = parse_header(Path(gu_git.module.__file__).read_text())["usage"].splitlines()[0]
    assert first[first.index("<") + 1:first.index(">")].split("|") == list(gu_git.module.VERBS)


@pytest.mark.parametrize("argv", [
    ("clone", "only-a-url"), ("log",), ("restore",), ("sync",), ("inspect",), ("tag",),
    ("fast-forward", "repo"), ("branches",), ("worktree", "repo", "add"),
    ("worktree", "repo", "add", "wt"), ("worktree", "repo", "remove"),
    ("worktree", "repo", "add", "wt", "--branch=-x"), ("reword", "repo", "--expect", "abc"),
    ("reword", "repo", "--expect", "abc", "--message", ""), ("apply-commits", "repo"),
    ("inspect", "/no/such/path"),
], ids=" ".join)
def test_a_bad_call_exits_2_and_says_why(gu_git, argv):
    answer = gu_git(*argv)
    assert (answer.code, answer.out) == (2, "")
    assert "error: " in answer.err


@pytest.mark.parametrize("verb", ["restore", "sync", "tag", "fast-forward", "apply-commits"])
def test_a_path_that_is_no_repository_exits_1(gu_git, tmp_path, verb):
    extra = {"fast-forward": ["--to", "main"],
             "apply-commits": ["--commit", "main", "--expect", "abcdef0"]}.get(verb, [])
    answer = gu_git(verb, tmp_path, *extra)
    assert (answer.code, answer.out) == (1, "")
    assert answer.err == f"error: {tmp_path} is not a git repository\n"


# ---- ending a git call ------------------------------------------------------------------------


def _alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


@pytest.fixture
def slow_hook(tmp_path):
    """(a repo whose commits wait on a hook that outlives them, the hook child's pid file)."""
    repo, pidfile = make_repo(tmp_path / "slow"), tmp_path / "hook-child.pid"
    install_hook(repo, "pre-commit", f"sleep 60 &\necho $! > {pidfile}\nwait\n")
    write(repo, f="edited\n")
    return repo, pidfile


@pytest.mark.slow     # waits for a one second deadline
def test_a_git_that_outlives_its_deadline_cleans_up_and_takes_its_hook_along(gu_git, slow_hook):
    """`commit -a` holds the index lock while its hook runs. Git deletes that lock only in its
    SIGTERM handler; the hook's child is reached only through the process group."""
    repo, pidfile = slow_hook
    util = gu_git.module
    with pytest.raises(subprocess.TimeoutExpired):
        util._git(repo, *util.FALLBACK_IDENTITY, "commit", "-a", "-qm", "slow", timeout=1)
    assert not (repo / ".git" / "index.lock").exists()
    assert not _alive(int(pidfile.read_text()))


def test_ending_the_util_ends_the_git_call_it_waits_on(gu_git, slow_hook):
    repo, pidfile = slow_hook
    called = subprocess.Popen(
        [sys.executable, gu_git.module.__file__, "sync", str(repo), "--no-pull", "--no-push"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True)
    deadline = time.monotonic() + 20
    while not (pidfile.exists() and pidfile.read_text().strip()):
        assert called.poll() is None and time.monotonic() < deadline, "the hook never ran"
        time.sleep(0.05)
    os.killpg(called.pid, signal.SIGTERM)
    assert called.wait(timeout=30) == 128 + signal.SIGTERM
    assert not _alive(int(pidfile.read_text()))


def test_the_rules_it_copies_are_the_schedulers(gu_git, tmp_path):
    """A uv script cannot import the package, so what both must agree on is held equal here."""
    util = gu_git.module
    assert util.TERM_GRACE_S == procgroup.TERM_GRACE_S
    assert util.FALLBACK_IDENTITY == libgit.IDENTITY_FLAGS
    repo = make_repo(tmp_path / "r")
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "--detach", str(linked))
    for tree in (repo, linked):
        assert util._lock_path(tree) == paths.repo_lock_path(tree)


# ---- clone ------------------------------------------------------------------------------------


def test_clone(gu_git, tmp_path):
    origin, _ = make_origin(tmp_path)
    target = tmp_path / "copy"
    assert gu_git("clone", origin, target, "--json").json == {
        "url": str(origin), "target": str(target), "branch": "main", "files": 1, "ok": True}
    again = gu_git("clone", origin, target)
    assert again.code == 1 and "is not empty" in again.err
    text = gu_git("clone", f"file://{origin}", tmp_path / "shallow", "--depth", "1")
    assert text.out == f"cloned file://{origin} -> {tmp_path / 'shallow'} (main, 1 files)\n"


def test_a_url_that_looks_like_an_option_is_a_url(gu_git, tmp_path, monkeypatch):
    marker = tmp_path / "injected"
    monkeypatch.chdir(tmp_path)
    answer = gu_git("clone", "--", f"--config=core.sshCommand=touch {marker}", "evil:repo")
    assert answer.code == 1
    assert not marker.exists()


# ---- log --------------------------------------------------------------------------------------


@pytest.fixture
def history(tmp_path):
    repo = make_repo(tmp_path / "r", a="hello\nworld\n")
    commit(repo, "second", b="more\n")
    return repo


def _subjects(answer) -> list[str]:
    return [c["subject"] for c in answer.json["commits"]]


def test_log_lists_commits_with_their_churn(gu_git, history):
    result = gu_git("log", history, "--json").json
    assert (result["count"], result["since"], result["paths"]) == (2, None, None)
    first = result["commits"][1]
    assert first["short"] == first["hash"][:10] and first["author"] == "Tester"
    assert (first["added"], first["removed"]) == (2, 0)
    assert first["files"] == [{"add": 2, "rem": 0, "path": "a.txt"}]
    assert result["hotspots"][0] == {"path": "a.txt", "churn": 2}
    text = gu_git("log", history).out
    assert "Tester: second\n  +1 -0 across 1 files\n    +1 -0 b.txt" in text
    assert text.endswith("churn hot-spots:\n       2  a.txt\n       1  b.txt\n")


@pytest.mark.parametrize(("flags", "subjects"), [
    (["--max", "1"], ["second"]), (["--limit", "1"], ["second"]),
    (["--path", "a.txt"], ["base"]), (["--file", "b.*"], ["second"]),
    (["--path", "a.txt", "--file", "b.txt"], ["second", "base"]),
    (["--since", "HEAD~1"], ["second"]), (["--since-commit", "HEAD~1"], ["second"]),
    (["--since", "HEAD~1", "--path", "a.txt"], []),
], ids=" ".join)
def test_log_narrows_and_every_alias_means_its_flag(gu_git, history, flags, subjects):
    assert _subjects(gu_git("log", history, *flags, "--json")) == subjects
    assert _subjects(gu_git("log", "--repo", history, *flags, "--json")) == subjects


def test_a_ref_that_looks_like_an_option_is_a_bad_ref(gu_git, history):
    written = history / "log-out"
    assert gu_git("log", history, f"--since=--output={written}").code == 1
    assert not list(history.glob("log-out*"))


# ---- restore ----------------------------------------------------------------------------------


def test_restore_by_name_reverts_a_tracked_file_and_deletes_an_untracked_one(gu_git, tmp_path):
    repo = make_repo(tmp_path / "r", keep="original\n")
    write(repo, keep="broken\n", new="made by the run\n", other="not named\n")
    assert gu_git("restore", repo, "keep.txt", "new.txt", "gone.txt", "--json").json == {
        "repo": str(repo), "restored": ["keep.txt"], "removed": ["new.txt"], "ok": True}
    assert (repo / "keep.txt").read_text() == "original\n"
    assert not (repo / "new.txt").exists()
    assert (repo / "other.txt").exists()


def test_restore_takes_the_index_back_too(gu_git, tmp_path):
    """What a refused commit leaves behind is STAGED, so restoring from the index would keep it."""
    repo = make_repo(tmp_path / "r", keep="original\n")
    write(repo, keep="staged edit\n", added="staged addition\n")
    git(repo, "add", "-A")
    assert gu_git("restore", repo).out == "restored=['.'] removed=[] ok=True\n"
    assert (repo / "keep.txt").read_text() == "original\n"
    assert (repo / "added.txt").exists(), "a whole restore removes nothing HEAD lacks"
    assert gu_git("restore", repo, "added.txt", "--json").json["removed"] == ["added.txt"]
    assert git(repo, "status", "--porcelain") == ""


def test_restore_refuses_what_is_not_its_own_to_delete(gu_git, tmp_path):
    repo, outside = make_repo(tmp_path / "r"), tmp_path / "outside.txt"
    outside.write_text("safe")
    (repo / "folder").mkdir()
    (repo / "way-out").symlink_to(tmp_path)
    names = ["../outside.txt", "way-out/outside.txt", ".git/HEAD", "folder"]
    answer = gu_git("restore", repo, *names, "--json")
    assert answer.code == 1
    assert [e["path"] for e in answer.json["errors"]] == names
    assert "error: ../outside.txt: outside the repository's working tree" in answer.err
    assert outside.exists() and (repo / ".git" / "HEAD").is_file()
    # a link is the repo's own to delete, its target is not
    assert gu_git("restore", repo, "way-out").code == 0
    assert outside.exists() and not (repo / "way-out").is_symlink()


def test_a_restore_git_refuses_is_reported(gu_git, tmp_path):
    repo = make_repo(tmp_path / "r")
    write(repo, f="edit\n")
    (repo / ".git" / "index.lock").touch()
    for names in (["f.txt"], []):
        answer = gu_git("restore", repo, *names, "--json")
        assert answer.code == 1 and answer.json["restored"] == []
        assert "index.lock" in answer.json["errors"][0]["error"]


def test_restore_needs_a_head_and_accepts_a_linked_worktree(gu_git, tmp_path):
    empty = tmp_path / "empty"
    git(tmp_path, "init", "-q", str(empty))
    assert "has no commit yet" in gu_git("restore", empty).err
    repo, linked = make_repo(tmp_path / "r"), tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "--detach", str(linked))
    write(linked, f="edit\n")
    assert gu_git("restore", linked, "f.txt").code == 0
    assert (linked / "f.txt").read_text() == "base\n"


# ---- inspect ----------------------------------------------------------------------------------


def test_inspect_answers_in_json_with_or_without_the_flag(gu_git, tmp_path):
    repo = make_repo(tmp_path / "r")
    write(repo, f="edited\n", größe="new\n")
    result = gu_git("inspect", repo).json
    assert result == gu_git("inspect", repo, "--json").json
    assert result["head"] == git(repo, "rev-parse", "HEAD")
    assert result["untracked"] == ["größe.txt"]
    assert " M f.txt" in result["status"] and "+edited" in result["diff"]
    assert gu_git("inspect", repo, "--path", "größe.txt").json["diff"] == ""


def test_inspect_says_why_it_cannot(gu_git, tmp_path):
    answer = gu_git("inspect", tmp_path)
    assert answer.code == 1
    assert answer.err.startswith(f"error: cannot inspect {tmp_path}: fatal: not a git repository")


# ---- tag --------------------------------------------------------------------------------------


def test_a_release_tag_names_an_earlier_commit_and_can_be_pushed_twice(gu_git, tmp_path):
    origin, repo = make_origin(tmp_path)
    released = git(repo, "rev-parse", "HEAD")
    tip = commit(repo, "next", f="next\n")
    made = gu_git("tag", repo, "v1", "--at", released, "-m", "release 1", "--push", "--json").json
    assert made == {"repo": str(repo), "tag": "v1", "at": released, "sha": released,
                    "existed": False, "created": True, "pushed": True, "ok": True}
    assert git(repo, "cat-file", "-t", "v1") == "tag"
    assert git(origin, "tag") == "v1"
    again = gu_git("tag", repo, "v1", "--at", released, "--push")
    assert again.out == f"tag=v1 sha={released} created=False existed=True pushed=True ok=True\n"
    # moving it is refused unless forced
    moved = gu_git("tag", repo, "v1")
    assert moved.code == 1 and "pass --force to move it" in moved.err
    assert gu_git("tag", repo, "v1", "--force", "--json").json["created"]
    assert git(repo, "rev-list", "-n1", "v1") == tip
    # ...and a moved tag the remote refuses is a failure
    refused = gu_git("tag", repo, "v1", "--push")
    assert refused.code == 1 and "push_error: " in refused.err


@pytest.mark.parametrize("name", ["..", "v1..v2", "v1 v2", "v1.lock", "v1\n", "_v1"])
def test_a_tag_name_git_could_misread_is_refused(gu_git, tmp_path, name):
    answer = gu_git("tag", make_repo(tmp_path / "r"), name)
    assert answer.code == 1 and "refusing tag name" in answer.err


def test_tag_lists_and_refuses_an_unknown_ref(gu_git, tmp_path):
    repo = make_repo(tmp_path / "r")
    assert gu_git("tag", repo).out == ""
    assert "does not name a commit" in gu_git("tag", repo, "v1", "--at", "no-such-ref").err
    assert "nowhere to push" in gu_git("tag", repo, "v1", "--push").err
    assert [t["tag"] for t in gu_git("tag", repo, "--json").json["tags"]] == ["v1"]
    assert gu_git("tag", repo).out.endswith("  tag    v1\n")
