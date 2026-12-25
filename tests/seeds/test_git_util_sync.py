"""The seeded `git` util's `sync` verb: commit, rebase onto origin, push; and what it does with a
conflict, a refusing hook or a staging that fails.
"""

from __future__ import annotations

import os

import pytest

from git_util_repos import (
    called_git_util,
    clone_of,
    commit,
    git,
    install_hook,
    make_origin,
    make_repo,
    write,
)


@pytest.fixture
def gu_git(monkeypatch, capsys):
    yield from called_git_util(monkeypatch, capsys)


# ---- the steps, and which of them ran ----------------------------------------------------------


def test_sync_commits_pulls_and_pushes(gu_git, tmp_path):
    origin, repo = make_origin(tmp_path)
    theirs = clone_of(origin, tmp_path / "theirs")
    commit(theirs, "their work", g="theirs\n")
    git(theirs, "push", "-q", "origin", "main")
    write(repo, f="mine\n")
    assert gu_git("sync", repo, "-m", "my work", "--json").json == {
        "repo": str(repo), "committed": True, "had_changes": True, "pulled": True,
        "pull_attempted": True, "pushed": True, "push_attempted": True, "ok": True}
    assert git(origin, "log", "--format=%s").splitlines() == ["my work", "their work", "base"]
    # before the rebase the remote's tip was tagged, so nothing of theirs can be lost
    rescue = git(repo, "tag", "--list", "git-sync-pre-rebase/main/*").splitlines()
    assert git(repo, "rev-parse", rescue[0]) == git(theirs, "rev-parse", "HEAD")


@pytest.mark.parametrize(("edited", "flags", "line"), [
    (True, ["--no-pull", "--no-push"],
     "committed=True pulled=False pushed=False ok=True  [not pushed — --no-push was given]"),
    (True, [], ("committed=True pulled=False pushed=False ok=True  "
               "[not pushed — no remote configured]")),
    (False, [], ("committed=False pulled=False pushed=False ok=True  "
                "[nothing to commit — working tree clean]")),
])
def test_a_step_that_did_not_run_is_explained(gu_git, tmp_path, edited, flags, line):
    repo = make_repo(tmp_path / "r")
    if edited:
        write(repo, f="edit\n")
    answer = gu_git("sync", repo, *flags)
    assert (answer.code, answer.out, answer.err) == (0, line + "\n", "")
    assert git(repo, "log", "-1", "--format=%s") == ("sync" if edited else "base")


def test_an_unreachable_remote_fails_loudly(gu_git, tmp_path):
    repo = make_repo(tmp_path / "r")
    git(repo, "remote", "add", "origin", str(tmp_path / "nowhere.git"))
    write(repo, f="edit\n")
    answer = gu_git("sync", repo)
    assert answer.code == 1
    assert answer.out == ("committed=True pulled=False pushed=False ok=False  "
                          "[push failed (see push_error)]\n")
    assert "pull_error: " in answer.err and "push_error: " in answer.err


def test_a_linked_worktree_syncs_and_its_lock_stays_out_of_the_tree(gu_git, tmp_path):
    repo, linked = make_repo(tmp_path / "r"), tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "-b", "side", str(linked))
    write(linked, f="edit\n")
    assert gu_git("sync", linked, "--no-pull", "--no-push", "--json").json["committed"]
    assert git(linked, "status", "--porcelain") == ""
    assert not (linked / ".rsched-commit.lock").exists()
    assert (repo / ".git" / "worktrees" / "linked" / "rsched-commit.lock").exists()


def test_a_repo_that_names_its_author_keeps_it_through_the_rebase(gu_git, tmp_path):
    """The rebase rewrites the replayed commit's COMMITTER, so it needs the same identity."""
    origin, repo = make_origin(tmp_path)
    theirs = clone_of(origin, tmp_path / "theirs")
    write(theirs, g="theirs\n")
    assert gu_git("sync", theirs, "-m", "theirs").code == 0
    git(repo, "config", "user.name", "Repo Owner")
    git(repo, "config", "user.email", "owner@example.invalid")
    write(repo, f="mine\n")
    assert gu_git("sync", repo, "-m", "mine").code == 0
    signed = git(repo, "log", "-2", "--format=%s|%an <%ae>|%cn <%ce>").splitlines()
    owner = "Repo Owner <owner@example.invalid>"
    fallback = "routine-scheduler <noreply@routine-scheduler.local>"
    assert signed == [f"mine|{owner}|{owner}", f"theirs|{fallback}|{fallback}"]


# ---- a commit or a staging that is refused ------------------------------------------------------


@pytest.mark.parametrize(("hook", "reason"), [
    ('echo "rejected: forbidden word" >&2\nexit 1\n', "rejected: forbidden word"),
    ("exit 1\n", "git commit was refused (exit 1) with no message"),
], ids=["with a reason", "in silence"])
def test_a_refused_commit_is_a_failure_and_nothing_is_pushed(gu_git, tmp_path, hook, reason):
    origin, repo = make_origin(tmp_path)
    earlier = commit(repo, "earlier local work", f="earlier\n")
    install_hook(repo, "commit-msg", hook)
    write(repo, f="the run's work\n")
    answer = gu_git("sync", repo, "--no-pull", "--json")
    assert answer.code == 1
    assert (answer.json["committed"], answer.json["had_changes"]) == (False, True)
    assert (answer.json["pushed"], answer.json["push_attempted"]) == (False, False)
    assert reason in answer.json["commit_error"] and f"commit_error: {reason}" in answer.err
    assert git(repo, "rev-parse", "HEAD") == earlier != git(origin, "rev-parse", "main")
    text = gu_git("sync", repo, "--no-pull").out
    assert text.endswith("[commit refused (see commit_error) — nothing was pushed]\n")


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes a read-only directory anyway")
def test_a_failed_staging_names_gits_reason_and_never_reads_as_nothing_to_commit(gu_git, tmp_path):
    repo = make_repo(tmp_path / "r")
    write(repo, f="work that must not be dropped in silence\n")
    objects = repo / ".git" / "objects"
    objects.chmod(0o500)
    for fan_out in objects.iterdir():
        fan_out.chmod(0o500)
    try:
        answer, text = gu_git("sync", repo, "--json"), gu_git("sync", repo)
    finally:
        objects.chmod(0o700)
        for fan_out in objects.iterdir():
            fan_out.chmod(0o700)
    assert answer.code == 1
    assert (answer.json["stage_failed"], answer.json["committed"]) == (True, False)
    assert answer.json["error"].startswith("git add -A failed: ")
    assert "permission" in answer.json["error"]
    assert text.out == "committed=False ok=False\n"
    assert text.err.startswith("error: git add -A failed: ")


# ---- conflicts ----------------------------------------------------------------------------------


@pytest.fixture
def diverged(tmp_path):
    """(origin, a clone whose local commit conflicts with origin's in three files)."""
    origin, mine = make_origin(tmp_path, shared="base\n", doomed="base\n", größe="base\n")
    theirs = clone_of(origin, tmp_path / "theirs")
    commit(theirs, "their work", shared="theirs\n", doomed="theirs\n", größe="theirs\n")
    git(theirs, "push", "-q", "origin", "main")
    (mine / "doomed.txt").unlink()
    commit(mine, "my work", shared="mine\n", größe="mine\n")
    return origin, mine


def test_a_conflict_is_aborted_unless_the_caller_asks_to_hold_it(gu_git, diverged):
    _, repo = diverged
    tip = git(repo, "rev-parse", "HEAD")
    answer = gu_git("sync", repo, "--no-push", "--json")
    assert answer.code == 1 and not answer.json["pulled"] and "conflicts" not in answer.json
    assert git(repo, "rev-parse", "main") == git(repo, "rev-parse", "HEAD") == tip


def test_a_held_conflict_is_classified_and_pushed_only_once_resolved(gu_git, diverged):
    origin, repo = diverged
    theirs = git(origin, "rev-parse", "main")
    held = gu_git("sync", repo, "--on-conflict", "hold", "--json")
    assert held.code == 1
    assert held.json["conflicts"] == [{"path": "doomed.txt", "kind": "modify-delete"},
                                      {"path": "größe.txt", "kind": "both-modified"},
                                      {"path": "shared.txt", "kind": "both-modified"}]
    assert held.json["rebase_in_progress"] and not held.json["push_attempted"]
    assert git(repo, "rev-parse", held.json["rescue_tag"]) == theirs
    write(repo, shared="both\n", doomed="theirs\n", größe="both\n")
    assert gu_git("sync", repo, "--continue", "--json").json == {
        "repo": str(repo), "rebase_in_progress": False, "resolved": True, "pushed": True,
        "ok": True}
    assert git(origin, "show", "main:shared.txt") == "both"
    assert git(origin, "log", "--format=%s", "main").splitlines() == ["my work", "their work",
                                                                      "base"]


def test_the_held_text_names_every_path_and_the_rescue_tag(gu_git, diverged):
    answer = gu_git("sync", diverged[1], "--on-conflict", "hold")
    head, *rows = answer.out.splitlines()
    assert head.startswith("CONFLICTS (3) — rebase held in progress; pre-rebase remote tip tagged "
                           "git-sync-pre-rebase/main/")
    assert rows == ["  modify-delete  doomed.txt", "  both-modified  größe.txt",
                    "  both-modified  shared.txt"]


def test_abort_rebase_returns_to_before_the_pull(gu_git, diverged):
    _, repo = diverged
    tip = git(repo, "rev-parse", "HEAD")
    gu_git("sync", repo, "--on-conflict", "hold")
    assert gu_git("sync", repo, "--abort-rebase").out == "aborted=True ok=True\n"
    assert git(repo, "symbolic-ref", "--short", "HEAD") == "main"
    assert git(repo, "rev-parse", "HEAD") == tip
    assert (repo / "shared.txt").read_text() == "mine\n"
    assert gu_git("sync", repo, "--abort-rebase", "--json").json["note"] == "no rebase in progress"


def test_continue_without_a_rebase_is_refused(gu_git, tmp_path):
    answer = gu_git("sync", make_repo(tmp_path / "r"), "--continue")
    assert (answer.code, answer.err) == (1, "error: no rebase in progress\n")


# ---- conflict markers are never recorded ---------------------------------------------------------


def _hold(gu_git, repo) -> str:
    """Hold the conflict with everything but shared.txt resolved; shared.txt as git left it."""
    assert gu_git("sync", repo, "--on-conflict", "hold").code == 1
    write(repo, doomed="theirs\n", größe="both\n")
    return (repo / "shared.txt").read_text()


@pytest.mark.parametrize("left", ["all", "only the divider", "windows line ends"])
def test_continue_refuses_a_file_that_still_holds_markers(gu_git, diverged, left):
    """`git add -A` marks an unmerged file resolved whatever it holds, so without this the
    markers were committed and pushed."""
    origin, repo = diverged
    published = git(origin, "rev-parse", "main")
    marked = _hold(gu_git, repo)
    write(repo, shared={"all": marked, "only the divider": "mine\n=======\ntheirs\n",
                        "windows line ends": marked.replace("\n", "\r\n")}[left])
    answer = gu_git("sync", repo, "--continue", "--json")
    assert answer.code == 1 and answer.json["rebase_in_progress"]
    assert answer.json["conflicts"] == [{"path": "shared.txt", "kind": "both-modified"}]
    assert "conflict markers are still in shared.txt (line " in answer.err
    assert git(origin, "rev-parse", "main") == published
    # nothing was staged, so the conflict is still there to resolve, and then lands
    assert "shared.txt" in git(repo, "ls-files", "-u")
    write(repo, shared="both\n")
    assert gu_git("sync", repo, "--continue").code == 0
    assert git(origin, "show", "main:shared.txt") == "both"


def test_continue_from_a_subdirectory_reads_the_whole_tree(gu_git, diverged):
    """`git add -A` stages all of it from there, a marked file outside the directory included."""
    origin, repo = diverged
    published = git(origin, "rev-parse", "main")
    _hold(gu_git, repo)
    (repo / "sub").mkdir()
    answer = gu_git("sync", repo / "sub", "--continue", "--json")
    assert answer.code == 1
    assert answer.json["conflicts"] == [{"path": "shared.txt", "kind": "both-modified"}]
    assert git(origin, "rev-parse", "main") == published


def test_marker_shaped_lines_of_the_file_itself_are_content(gu_git, tmp_path):
    """A document about conflicts, or a heading underlined with seven signs, can be resolved."""
    page = "Heading\n=======\n<<<<<<< an example\n{}\n>>>>>>> of a conflict\n"
    origin, repo = make_origin(tmp_path, shared=page.format("base"))
    theirs = clone_of(origin, tmp_path / "theirs")
    commit(theirs, "their work", shared=page.format("theirs"))
    git(theirs, "push", "-q", "origin", "main")
    commit(repo, "my work", shared=page.format("mine"))
    assert gu_git("sync", repo, "--on-conflict", "hold").code == 1
    assert gu_git("sync", repo, "--continue").code == 1
    write(repo, shared=page.format("both"))
    assert gu_git("sync", repo, "--continue").code == 0
    assert git(origin, "show", "main:shared.txt") + "\n" == page.format("both")


@pytest.mark.parametrize("start", ["merge", "cherry-pick"])
def test_a_plain_sync_does_not_commit_the_markers_of_an_unfinished_merge(gu_git, tmp_path, start):
    repo = make_repo(tmp_path / "r")
    git(repo, "checkout", "-qb", "side")
    commit(repo, "side", f="side\n")
    git(repo, "checkout", "-q", "main")
    tip = commit(repo, "main", f="main\n")
    with pytest.raises(Exception, match="non-zero exit status"):
        git(repo, start, "side")
    answer = gu_git("sync", repo, "--json")
    assert answer.code == 1 and not answer.json["committed"]
    assert not answer.json["rebase_in_progress"]
    assert git(repo, "rev-parse", "HEAD") == tip
    text = gu_git("sync", repo).out
    assert text == ("CONFLICTS (1) — an unfinished merge; nothing was committed\n"
                    "  both-modified  f.txt\n")
    write(repo, f="both\n")
    assert gu_git("sync", repo).code == 0
    assert git(repo, "show", "HEAD:f.txt") == "both"
