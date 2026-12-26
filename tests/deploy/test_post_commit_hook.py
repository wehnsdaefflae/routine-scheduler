"""`deploy/post-commit` — the merge queue's enforcement half: a commit that advances `main`
outside the queue is said out loud, and nothing else is. The queue
(`deploy/merge-to-main.py`) assigns the version from main's own newest CHANGELOG header, takes
a lease so two writers cannot land at once, and records both in the commit it makes; three
kinds of writer ship to this main, so a path every writer MAY take orders nobody. The
DISCRIMINATION is the whole test surface, because a warning that fires on correct work is worth
less than none: a release lands as a fast-forward (no commit, so no hook), the merge step's own
renumbering commit carries the trailer, and every item commit is made on its own branch — so
only a commit made while HEAD is `main` without that trailer is the bypass.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

HOOK = Path(__file__).resolve().parents[2] / "deploy/post-commit"
WARNING = "OUTSIDE the merge queue"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          timeout=60, check=True).stdout.strip()


def _hooked_repo(tmp_path: Path) -> Path:
    """A repo with one commit and the hook installed, and NO remote: the hook's push half is
    best-effort and says nothing without one, so every assertion here is about the warning.
    """
    repo = tmp_path / "hooked"
    repo.mkdir()
    _git(repo, "init", "--quiet", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "a.txt").write_text("one\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "--quiet", "-m", "first")
    hooks = repo / ".git" / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    (hooks / "post-commit").write_text(HOOK.read_text(encoding="utf-8"), encoding="utf-8")
    (hooks / "post-commit").chmod(0o755)
    (repo / "deploy").mkdir()
    (repo / "deploy" / "merge-to-main.py").write_text("# the queue\n", encoding="utf-8")
    return repo


def _commit(repo: Path, body: str, text: str) -> subprocess.CompletedProcess:
    (repo / "a.txt").write_text(text, encoding="utf-8")
    return subprocess.run(["git", "commit", "--quiet", "-am", body], cwd=repo,
                          capture_output=True, text=True, timeout=60, check=False)


def test_a_commit_on_main_without_the_trailer_warns(tmp_path):
    """The bypass the queue exists to stop: no gate verdict recorded for those bytes, no lease
    taken against another writer, no version assigned from main. The hook says so, names the
    merge path, and still exits 0 — a post-commit hook runs when the commit already exists, and
    one that failed it afterwards would teach writers to disable the hook."""
    repo = _hooked_repo(tmp_path)
    proc = _commit(repo, "a release by hand", "two\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert WARNING in proc.stderr, proc.stderr
    assert "deploy/merge-to-main.py merge" in proc.stderr, proc.stderr
    assert _git(repo, "log", "-1", "--format=%s", "main") == "a release by hand"


def test_the_merge_steps_own_commit_is_not_a_bypass(tmp_path):
    """The commit the merge step makes carries `Merge-gate-stamp:` and becomes main's tip. A
    warning there would fire on every correct release, which is the fastest way to teach a
    reader to ignore it."""
    repo = _hooked_repo(tmp_path)
    proc = _commit(repo, "The merge records the gate of this candidate\n\n"
                         "Merge-gate-stamp: 1796049163423202347-release\n"
                         "Merge-delta-class: prose\n", "two\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert WARNING not in proc.stderr, proc.stderr


def test_a_commit_on_a_candidate_branch_is_never_a_bypass(tmp_path):
    """Every item commit of every release is made on its own branch and carries no trailer by
    design — the branch is where work belongs, so warning there would warn about the queue
    being used correctly."""
    repo = _hooked_repo(tmp_path)
    _git(repo, "checkout", "--quiet", "-b", "audit/D303")
    proc = _commit(repo, "one item of a release", "two\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert WARNING not in proc.stderr, proc.stderr


def test_the_merges_own_commit_is_not_pushed_from_the_candidate_branch(tmp_path):
    """The merge may still take that commit back, and origin's copy of the branch would keep it.
    Every other commit on the branch is pushed, and main's tip is pushed by the merge itself."""
    repo = _hooked_repo(tmp_path)
    _git(tmp_path, "init", "--quiet", "--bare", "-b", "main", "origin.git")
    _git(repo, "remote", "add", "origin", str(tmp_path / "origin.git"))
    _git(repo, "checkout", "--quiet", "-b", "audit/cand")
    _commit(repo, "one item of a release", "two\n")
    pushed = _git(repo, "rev-parse", "HEAD")
    assert _git(tmp_path / "origin.git", "rev-parse", "audit/cand") == pushed

    proc = _commit(repo, "The merge assigns this candidate 0.2.0\n\nMerge-gate-stamp: 111\n",
                   "three\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _git(repo, "rev-parse", "HEAD") != pushed
    assert _git(tmp_path / "origin.git", "rev-parse", "audit/cand") == pushed


def test_the_warning_goes_to_stderr_and_leaves_stdout_clean(tmp_path):
    """A hook's stdout rides whatever ran the commit — a script parsing it, a session's log. The
    diagnostic belongs on stderr, where the push failure already goes."""
    repo = _hooked_repo(tmp_path)
    proc = _commit(repo, "a release by hand", "two\n")
    assert WARNING not in proc.stdout, proc.stdout
    assert WARNING in proc.stderr, proc.stderr


def test_a_repo_without_a_merge_queue_is_never_warned(tmp_path):
    """The same file is every managed repo's hook — a routine's, the library's — and a routine's
    runs commit to their own `main` all day. Only the repo that HAS the queue can bypass it."""
    repo = _hooked_repo(tmp_path)
    (repo / "deploy" / "merge-to-main.py").unlink()
    proc = _commit(repo, "a routine run's autocommit", "two\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert WARNING not in proc.stderr, proc.stderr
