"""The seeded `git` util's maintenance verbs: fast-forward, branches, worktree, reword and
apply-commits. Each changes a repository only when it can prove the change loses nothing.
"""

from __future__ import annotations

import shutil

import pytest

from git_util_repos import called_git_util, commit, git, make_origin, make_repo, write


@pytest.fixture
def gu_git(monkeypatch, capsys):
    yield from called_git_util(monkeypatch, capsys)


# ---- fast-forward -----------------------------------------------------------------------------


@pytest.fixture
def behind(tmp_path):
    """(a checkout of `main` at "base", its tip, the tip of `ahead` one commit on)."""
    repo = make_repo(tmp_path / "r")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-qb", "ahead")
    tip = commit(repo, "next", f="next\n")
    git(repo, "checkout", "-q", "main")
    return repo, base, tip


def test_fast_forward_advances_to_a_descendant_and_is_repeatable(gu_git, behind):
    repo, base, tip = behind
    assert gu_git("fast-forward", repo, "--to", "ahead", "--expect", base[:8]).json == {
        "repo": str(repo), "before": base, "to": "ahead", "advanced": True, "ok": True,
        "target": tip, "after": tip}
    again = gu_git("fast-forward", repo, "--to", tip)
    assert again.code == 0 and not again.json["advanced"]


@pytest.mark.parametrize(("expect", "to", "why"), [
    ("0" * 40, "ahead", "HEAD changed: expected 0000"),
    ("HEAD", "ahead", "HEAD changed: expected HEAD"),         # trivially true, so no guard
    ("main", "ahead", "HEAD changed: expected main"),
    ("", "no-such-ref", "'no-such-ref' does not name a commit"),
    ("", "--output=x", "'--output=x' does not name a commit"),
])
def test_fast_forward_refuses_a_stale_guard_and_an_unknown_target(gu_git, behind, expect, to, why):
    repo, base, _ = behind
    answer = gu_git("fast-forward", repo, f"--to={to}", *(["--expect", expect] if expect else []))
    assert answer.code == 1 and why in answer.json["error"]
    assert git(repo, "rev-parse", "HEAD") == base


def test_fast_forward_refuses_a_dirty_or_divergent_checkout(gu_git, behind):
    repo, _, tip = behind
    write(repo, untracked="keep\n")
    assert "not clean" in gu_git("fast-forward", repo, "--to", tip).json["error"]
    diverged = commit(repo, "divergent")
    assert "divergence is refused" in gu_git("fast-forward", repo, "--to", tip).json["error"]
    assert git(repo, "rev-parse", "HEAD") == diverged


def test_fast_forward_tells_an_unreadable_checkout_from_a_dirty_one(gu_git, behind):
    repo, _, tip = behind
    (repo / ".git" / "index").write_bytes(b"not an index")
    error = gu_git("fast-forward", repo, "--to", tip).json["error"]
    assert "index" in error and "not clean" not in error


def test_fast_forward_fetches_first_when_asked(gu_git, tmp_path):
    _, repo = make_origin(tmp_path)
    published = commit(tmp_path / "seed", "published", f="new\n")
    git(tmp_path / "seed", "push", "-q", str(tmp_path / "origin.git"), "main")
    assert not gu_git("fast-forward", repo, "--to", "origin/main").json["advanced"]
    assert gu_git("fast-forward", repo, "--to", "origin/main", "--fetch").json["after"] == published


# ---- branches ---------------------------------------------------------------------------------


@pytest.fixture
def published(tmp_path):
    """(origin, a clone) with the remote heads `shipped` (nothing main lacks) and `unshipped`."""
    origin, repo = make_origin(tmp_path)
    git(repo, "branch", "shipped")
    git(repo, "checkout", "-qb", "unshipped")
    commit(repo, "unshipped work", f="new\n")
    git(repo, "checkout", "-q", "main")
    git(repo, "push", "-q", "origin", "shipped", "unshipped")
    return origin, repo


def test_branches_prunes_only_what_is_shipped(gu_git, published):
    origin, repo = published
    listed = gu_git("branches", repo).json
    assert (listed["remote"], listed["base"]) == ("origin", "main")
    assert {b["branch"]: (b["unshipped"], b["deleted_remote"], b["deleted_local"])
            for b in listed["branches"]} == {"shipped": (0, False, False),
                                             "unshipped": (1, False, False)}
    pruned = {b["branch"]: b for b in gu_git("branches", repo, "--prune-shipped").json["branches"]}
    assert pruned["shipped"]["deleted_remote"] and pruned["shipped"]["deleted_local"]
    assert not pruned["unshipped"]["deleted_remote"]
    assert git(origin, "branch", "--format=%(refname:short)").split() == ["main", "unshipped"]


def test_a_local_branch_with_work_of_its_own_outlives_its_shipped_remote(gu_git, published):
    _, repo = published
    git(repo, "checkout", "-q", "shipped")
    commit(repo, "local only", f="local\n")
    git(repo, "checkout", "-q", "main")
    rows = {b["branch"]: b for b in gu_git("branches", repo, "--prune-shipped").json["branches"]}
    assert rows["shipped"]["deleted_remote"] and not rows["shipped"]["deleted_local"]
    assert rows["shipped"]["local_retained_reason"] == "local branch has unshipped commits"


# ---- worktree ---------------------------------------------------------------------------------


def test_a_relative_worktree_path_is_the_repos_not_the_callers(gu_git, tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "r")
    monkeypatch.chdir(tmp_path)
    added = gu_git("worktree", repo, "add", "wt", "--branch", "side").json
    assert (added["ok"], added["operation"]) == (True, "add")
    assert (repo / "wt" / "f.txt").is_file() and not (tmp_path / "wt").exists()
    assert "branch refs/heads/side" in gu_git("worktree", repo, "list").json["output"]
    assert gu_git("worktree", repo, "remove", "wt", "--branch", "side").code == 0
    assert not (repo / "wt").exists() and "side" not in git(repo, "branch")


def test_removing_a_worktree_never_loses_work(gu_git, tmp_path):
    repo, wt = make_repo(tmp_path / "r"), tmp_path / "wt"
    gu_git("worktree", repo, "add", wt, "--branch", "side")
    write(wt, untracked="keep me\n")
    assert gu_git("worktree", repo, "remove", wt).code == 1
    commit(wt, "unshipped")
    wrong = gu_git("worktree", repo, "remove", wt, "--branch", "other")
    assert "worktree branch is 'side', not 'other'" in wrong.err
    assert "unshipped commits" in gu_git("worktree", repo, "remove", wt, "--branch", "side").err
    assert wt.is_dir()
    assert gu_git("worktree", repo, "remove", wt).code == 0
    assert "side" in git(repo, "branch")


def test_an_existing_branch_is_attached_even_after_its_worktree_vanished(gu_git, tmp_path):
    repo, wt = make_repo(tmp_path / "r"), tmp_path / "wt"
    git(repo, "branch", "side")
    assert gu_git("worktree", repo, "add", wt, "--branch", "side").code == 0
    shutil.rmtree(wt)
    assert gu_git("worktree", repo, "add", wt, "--branch", "side").code == 0
    gu_git("worktree", repo, "remove", wt)
    ignored = gu_git("worktree", repo, "add", wt, "--branch", "side", "--at", "main")
    assert ignored.code == 1 and "--at 'main' would be ignored" in ignored.err
    assert not wt.exists()


def test_a_git_call_that_fails_is_reported_in_gits_words(gu_git, tmp_path):
    """Not only as the exit status of a command line."""
    repo = make_repo(tmp_path / "r")
    answer = gu_git("worktree", repo, "remove", "nowhere")
    assert answer.code == 1
    assert "is not a working tree" in answer.err
    assert "exit status" not in answer.err


# ---- reword -----------------------------------------------------------------------------------


def test_reword_changes_the_message_and_nothing_else(gu_git, tmp_path):
    _, repo = make_origin(tmp_path)
    write(repo, f="contribution\n")
    git(repo, "commit", "-qam", "old", "--author=Contributor <c@example.invalid>")
    head = git(repo, "rev-parse", "HEAD")
    write(repo, f="pending, staged\n")
    git(repo, "add", "-A")
    write(repo, untracked="pending\n")
    result = gu_git("reword", repo, "--expect", head[:9], "--message", "new").json
    assert result == {"ok": True, "old_head": head, "head": git(repo, "rev-parse", "HEAD"),
                      "tree": git(repo, "rev-parse", f"{head}^{{tree}}"), "pushed": False,
                      "author_preserved": True, "pending_edits_preserved": True}
    assert git(repo, "log", "-1", "--format=%s|%an") == "new|Contributor"
    assert git(repo, "status", "--porcelain").splitlines() == ["M  f.txt", "?? untracked.txt"]


def test_reword_refuses_a_shipped_tip_and_a_stale_guard(gu_git, tmp_path):
    _, repo = make_origin(tmp_path)
    shipped = git(repo, "rev-parse", "HEAD")
    assert "already shipped" in gu_git("reword", repo, "--expect", shipped, "--message", "x").err
    commit(repo, "local", f="local\n")
    stale = gu_git("reword", repo, "--expect", shipped, "--message", "x")
    assert stale.code == 1 and "HEAD changed" in stale.err


def test_reword_works_where_there_is_no_remote_to_have_shipped_to(gu_git, tmp_path):
    repo = make_repo(tmp_path / "r")
    head = git(repo, "rev-parse", "HEAD")
    assert gu_git("reword", repo, "--expect", head, "--message", "reworded").code == 0
    assert git(repo, "log", "-1", "--format=%s") == "reworded"


# ---- apply-commits ----------------------------------------------------------------------------


def test_apply_commits_replays_without_committing(gu_git, behind):
    repo, base, tip = behind
    result = gu_git("apply-commits", repo, "--commit", "ahead", "--expect", base).json
    assert (result["ok"], result["applied"], result["after"]) == (True, [tip], base)
    assert "f.txt" in result["diff_stat"]
    assert (repo / "f.txt").read_text() == "next\n"
    dirty = gu_git("apply-commits", repo, "--commit", "ahead", "--expect", base)
    assert dirty.code == 1 and "must be clean" in dirty.json["error"]


@pytest.mark.parametrize(("ref", "expect", "why"), [
    ("ahead", "0" * 40, "HEAD does not match --expect"),
    ("--bad-ref", None, "'--bad-ref' is not a commit"),
])
def test_apply_commits_changes_nothing_on_a_bad_guard_or_ref(gu_git, behind, ref, expect, why):
    repo, base, _ = behind
    answer = gu_git("apply-commits", repo, f"--commit={ref}", "--expect", expect or base)
    assert answer.code == 1 and why in answer.json["error"]
    assert git(repo, "status", "--porcelain") == ""


def test_a_conflicting_replay_restores_the_checkout(gu_git, behind):
    repo, _, tip = behind
    git(repo, "checkout", "-qb", "other")
    extra = commit(repo, "applies cleanly", g="new\n")
    git(repo, "checkout", "-q", "main")
    ours = commit(repo, "ours", f="ours\n")
    answer = gu_git("apply-commits", repo, "--commit", extra, "--commit", tip, "--expect", ours)
    assert answer.code == 1
    assert answer.json["restored"] and answer.json["sequencer_quit"]
    assert git(repo, "rev-parse", "HEAD") == ours
    assert git(repo, "status", "--porcelain") == ""
    assert (repo / "f.txt").read_text() == "ours\n"
