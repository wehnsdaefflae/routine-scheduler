"""What a commit through `libgit` takes and what it leaves: only the paths it is given, under the
repository's lock, as the neutral identity, and only in the repository rooted at the directory it
is given."""

from __future__ import annotations

import subprocess
from pathlib import Path

from rsched.core.paths import repo_lock_path
from rsched.git import libgit
from rsched.utils import library
from run_builders import git_in


def _git(home, *args: str) -> str:
    return git_in(home, *args).stdout


def _head_files(home) -> list[str]:
    return _git(home, "show", "--name-only", "--format=", "HEAD").split()


def test_commit_scoped_add_does_not_sweep_sibling(tmp_path):
    """Writer B committing its own path never sweeps writer A's file, written and not yet
    committed, into B's commit."""
    library.ensure_library(tmp_path)
    (tmp_path / "utils" / "adder").mkdir(parents=True)
    (tmp_path / "utils" / "adder" / "main.py").write_text("# a\n", encoding="utf-8")
    (tmp_path / "playbooks" / "brief").mkdir(parents=True)
    (tmp_path / "playbooks" / "brief" / "MAIN.md").write_text("# b\n", encoding="utf-8")

    assert libgit.commit(tmp_path, "add playbook", paths=["playbooks/brief"],
                         routines_home=None).status == "committed"
    assert _head_files(tmp_path) == ["playbooks/brief/MAIN.md"]        # A's util NOT swept in
    assert "utils/adder/main.py" in _git(tmp_path, "status", "--porcelain", "-uall")

    assert libgit.commit(tmp_path, "add util", paths=["utils/adder"],
                         routines_home=None).status == "committed"
    assert _head_files(tmp_path) == ["utils/adder/main.py"]


def test_commit_scoped_add_stages_a_deletion(tmp_path):
    """`-A -- <path>` inside the scope stages removals too (remove_util's case)."""
    library.ensure_library(tmp_path)
    d = tmp_path / "utils" / "gone"
    d.mkdir(parents=True)
    (d / "main.py").write_text("# x\n", encoding="utf-8")
    libgit.commit(tmp_path, "add", paths=["utils/gone"], routines_home=None)
    (d / "main.py").unlink()
    d.rmdir()
    assert libgit.commit(tmp_path, "remove", paths=["utils/gone"],
                         routines_home=None).status == "committed"
    assert _head_files(tmp_path) == ["utils/gone/main.py"]             # the deletion


def test_commit_unscoped_stages_everything(tmp_path):
    home = tmp_path / "library"
    library.ensure_library(home)
    (home / "one.txt").write_text("1\n", encoding="utf-8")
    (home / "two.txt").write_text("2\n", encoding="utf-8")
    assert libgit.commit(home, "both", routines_home=None).status == "committed"
    assert set(_head_files(home)) == {"one.txt", "two.txt"}


def test_commit_exclude_leaves_a_path_unstaged(tmp_path):
    """`exclude` keeps a path out of the stage — untracked stays untracked, a tracked one
    keeps its committed version — through git's own :(exclude) pathspec, scoped or not."""
    home = tmp_path / "r"
    home.mkdir()
    _init_repo(home)
    (home / "keep.txt").write_text("k", encoding="utf-8")
    (home / "big.bin").write_text("b" * 10, encoding="utf-8")
    assert libgit.commit(home, "first", exclude=["big.bin"],
                         routines_home=None).status == "committed"
    assert _head_files(home) == ["keep.txt"]
    assert "?? big.bin" in _git(home, "status", "--porcelain")
    libgit.commit(home, "big too", routines_home=None)
    for name in ("keep.txt", "big.bin"):
        (home / name).write_text("changed", encoding="utf-8")
    libgit.commit(home, "scoped", paths=["."], exclude=["big.bin"], routines_home=None)
    assert _head_files(home) == ["keep.txt"]
    assert _git(home, "show", "HEAD:big.bin") == "b" * 10


def test_commit_only_leaves_what_somebody_staged_out_of_it(tmp_path):
    _init_repo(tmp_path)
    for name in ("mine.txt", "theirs.txt"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    git_in(tmp_path, "add", "theirs.txt")
    assert libgit.commit(tmp_path, "mine", paths=["mine.txt"], only=True,
                         routines_home=None).status == "committed"
    assert _head_files(tmp_path) == ["mine.txt"]
    assert "A  theirs.txt" in _git(tmp_path, "status", "--porcelain")


def test_commit_says_clean_and_unversioned_apart_from_failed(tmp_path):
    """Nothing to commit and no repo at all are answers, not failures: a path that never
    existed stages nothing; a directory outside any repo has no history to write."""
    library.ensure_library(tmp_path / "lib")
    assert libgit.commit(tmp_path / "lib", "empty", paths=["utils/nope"],
                         routines_home=None).status == "clean"
    assert libgit.commit(tmp_path / "lib", "again", routines_home=None).status == "clean"
    (tmp_path / "loose").mkdir()
    assert libgit.commit(tmp_path / "loose", "x", routines_home=None).status == "unversioned"


def test_a_worktrees_lock_lives_in_its_git_dir_not_in_its_tree(tmp_path):
    """A linked worktree (or a submodule) has a `.git` FILE naming its git dir elsewhere; a lock
    beside that file would lie in the work tree, where every commit's `add -A` stages it."""
    main = tmp_path / "main"
    library.ensure_library(main)
    wt = tmp_path / "wt"
    git_in(main, "worktree", "add", "--detach", "-q", str(wt))
    lock = repo_lock_path(wt / "sub")
    gitdir = Path(libgit.git(wt, "rev-parse", "--absolute-git-dir").stdout.strip())
    assert lock == gitdir.resolve() / "rsched-commit.lock"
    (wt / "note.txt").write_text("n\n", encoding="utf-8")
    assert libgit.commit(wt, "in the worktree", routines_home=None).status == "committed"
    assert _head_files(wt) == ["note.txt"]                       # the lock was not swept in
    assert _git(wt, "status", "--porcelain") == ""


def _init_repo(path) -> None:
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"],
                 ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(path), *args], check=True)


def test_autocommit_takes_the_repo_lock(tmp_path):
    """The run-end autocommit and a `git sync` of the same directory take turns on one lock."""
    from rsched.engine.finish.autocommit import autocommit

    _init_repo(tmp_path)
    (tmp_path / "state.txt").write_text("x\n", encoding="utf-8")
    autocommit(tmp_path, "run state")
    assert (tmp_path / ".git" / "rsched-commit.lock").exists()
    assert "run state" in _git(tmp_path, "log", "-1", "--format=%s")


def test_recipe_snapshot_takes_the_repo_lock(tmp_path):
    from rsched.library.recipe_versions import current_recipe_commit

    _init_repo(tmp_path)
    (tmp_path / "main.md").write_text("# recipe\n", encoding="utf-8")   # a dirty recipe file
    assert current_recipe_commit(tmp_path, routines_home=None)          # snapshotted into a commit
    assert (tmp_path / ".git" / "rsched-commit.lock").exists()


def test_commit_supplies_neutral_identity_without_repo_config(tmp_path, monkeypatch):
    """A repository that never persisted an identity still commits, and never as the host's user
    (F318)."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    home = tmp_path / "no-identity"
    home.mkdir()
    libgit.git(home, "init", "-q", "-b", "main")     # deliberately NO identity config
    (home / "f.txt").write_text("x", encoding="utf-8")
    assert libgit.commit(home, "first", routines_home=None).status == "committed"
    r = libgit.git(home, "log", "-1", "--format=%an <%ae>")
    assert r.stdout.strip() == "routine-scheduler <noreply@routine-scheduler.local>"


def test_each_library_write_of_the_console_commits_under_its_own_subject(tmp_path):
    """The subjects are how the library's writes are read back: each names the verb, the document
    and that it came from the web."""
    from servers import authed_client, seeded_server

    server = seeded_server(tmp_path, kinds=("workflows", "rules", "permissions", "playbooks"))
    home = server.libraries_home
    libgit.init_repo(home, first_commit="seed the library")
    kept = (home / "workflows" / "general-task.py").read_text(encoding="utf-8")

    with authed_client(server) as c:
        pb = c.get("/api/playbooks/research-and-report").json()["content"]
        edited = pb.replace("## Instructions", "## Instructions\n\n1. Be thorough.", 1)
        assert c.put("/api/playbooks/research-and-report",
                     json={"content": edited}).status_code == 200
        assert c.delete("/api/playbooks/research-and-report").status_code == 200
        # a REAL change: an identical body commits nothing
        assert c.put("/api/workflows/general-task",
                     json={"content": kept + "\n# edited via the Library tab\n"}
                     ).status_code == 200
        assert c.delete("/api/workflows/general-task").status_code == 200

    assert _git(home, "log", "--format=%s").splitlines() == [
        "delete workflows/general-task.py via web",
        "edit workflows/general-task.py via web",
        "delete playbook research-and-report via web",
        "edit playbook research-and-report via web",
        "seed the library",
    ]


# ---- only the repository rooted at the directory given ---------------------------------------


def _inside_another_repo(tmp_path: Path) -> tuple[Path, Path]:
    """An operator's own repository, and a managed directory in it that is no repository."""
    outer = tmp_path / "outer"
    managed = outer / "routines" / "r"
    managed.mkdir(parents=True)
    (outer / "mine.txt").write_text("x\n", encoding="utf-8")
    git_in(outer, "init", "-q", "-b", "main")
    git_in(outer, "add", "-A")
    git_in(outer, "commit", "-qm", "the operator's")
    (managed / "notes.md").write_text("a run's file\n", encoding="utf-8")
    return outer, managed


def test_a_directory_without_a_repository_never_commits_into_the_one_around_it(tmp_path):
    """A run can delete its own `.git`, and a home can lie in a repository of the operator's:
    either way the commit would put the run's files on the operator's branch."""
    outer, managed = _inside_another_repo(tmp_path)
    assert libgit.commit(managed, "run", routines_home=None).status == "unversioned"
    with libgit.writing(managed, routines_home=None) as writer:
        assert writer.commit("run").failed
    assert _git(outer, "log", "--format=%s").split("\n")[:-1] == ["the operator's"]
    assert _git(outer, "status", "--porcelain", "-uall").strip() == "?? routines/r/notes.md"


def test_no_engine_git_answers_for_the_repository_around_a_directory(tmp_path):
    _outer, managed = _inside_another_repo(tmp_path)
    assert libgit.git(managed, "status", "--porcelain").returncode == 128
    assert libgit.git_log(managed) == []
