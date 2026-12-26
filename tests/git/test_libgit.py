"""Concurrency safety for the shared library repo: the scoped-add anti-sweep, the per-repo
lock path, the advisory file lock, and mode-preserving atomic writes. What a commit answers
when git's index lock is in the way is tests/git/test_git_locks.py.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

from rsched.core.paths import atomic_write, file_lock, repo_lock_path
from rsched.git import libgit
from rsched.utils import library
from run_builders import git_in

#: This checkout's package, never the installed one (F495: a bare pytest in a worktree imports
#: the live tree's `src/`).
SRC = Path(__file__).resolve().parents[2] / "src" / "rsched"


def _git(home, *args: str) -> str:
    return git_in(home, *args).stdout


def _head_files(home) -> list[str]:
    return _git(home, "show", "--name-only", "--format=", "HEAD").split()


def test_commit_scoped_add_does_not_sweep_sibling(tmp_path):
    """The core race fix: writer B committing its own path must NOT sweep writer A's
    just-written-but-uncommitted file into B's commit."""
    library.ensure_library(tmp_path)
    (tmp_path / "utils" / "adder").mkdir(parents=True)
    (tmp_path / "utils" / "adder" / "main.py").write_text("# a\n", encoding="utf-8")
    (tmp_path / "playbooks" / "brief").mkdir(parents=True)
    (tmp_path / "playbooks" / "brief" / "MAIN.md").write_text("# b\n", encoding="utf-8")

    assert libgit.commit(tmp_path, "add playbook", paths=["playbooks/brief"], routines_home=None).status == "committed"
    assert _head_files(tmp_path) == ["playbooks/brief/MAIN.md"]        # A's util NOT swept in
    assert "utils/adder/main.py" in _git(tmp_path, "status", "--porcelain", "-uall")

    assert libgit.commit(tmp_path, "add util", paths=["utils/adder"], routines_home=None).status == "committed"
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
    assert libgit.commit(tmp_path, "remove", paths=["utils/gone"], routines_home=None).status == "committed"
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
    assert libgit.commit(home, "first", exclude=["big.bin"], routines_home=None).status == "committed"
    assert _head_files(home) == ["keep.txt"]
    assert "big.bin" in _git(home, "status", "--porcelain")   # still untracked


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
    """A linked worktree (or a submodule) has a `.git` FILE naming its git dir elsewhere. The
    lock beside that file was a file IN the work tree, so every commit's `add -A` staged it."""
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


def test_repo_lock_path_targets_the_git_dir(tmp_path):
    (tmp_path / ".git").mkdir()
    sub = tmp_path / "utils" / "x"
    sub.mkdir(parents=True)
    want = tmp_path.resolve() / ".git" / "rsched-commit.lock"
    assert repo_lock_path(sub) == want            # any subdir agrees on one lock
    assert repo_lock_path(tmp_path) == want


def test_file_lock_is_exclusive_then_reacquirable(tmp_path):
    lock = tmp_path / "x.lock"
    with file_lock(lock) as first:
        assert first is True
        with file_lock(lock, timeout=0.1) as second:
            assert second is False                # held → caller proceeds best-effort
    with file_lock(lock, timeout=0.1) as third:   # released on exit
        assert third is True


def _init_repo(path) -> None:
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"],
                 ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(path), *args], check=True)


def test_autocommit_takes_the_repo_lock(tmp_path):
    """The routine-dir autocommit runs under the same per-repo lock `git sync` takes,
    so a target's autocommit and the improver's `git sync` of that target take turns."""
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
    assert current_recipe_commit(tmp_path, routines_home=None)                             # snapshotted into a commit
    assert (tmp_path / ".git" / "rsched-commit.lock").exists()


def test_atomic_write_mode(tmp_path):
    p = tmp_path / "f"
    atomic_write(p, "x\n", mode=0o750)
    assert p.stat().st_mode & 0o777 == 0o750
    atomic_write(p, "y\n", mode=p.stat().st_mode & 0o7777)   # overwrite preserves bits
    assert p.stat().st_mode & 0o777 == 0o750
    atomic_write(tmp_path / "h", "z\n")                       # no mode → mkstemp 0600
    assert (tmp_path / "h").stat().st_mode & 0o777 == 0o600


def test_commit_supplies_neutral_identity_without_repo_config(tmp_path, monkeypatch):
    """F318: libgit.commit carries the neutral identity as -c flags, so a repo that never
    persisted user.name/email (e.g. a routine dir the run-end autocommit adopts) still
    commits — and never as the host user."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    home = tmp_path / "no-identity"
    home.mkdir()
    libgit.git(home, "init", "-q", "-b", "main")     # deliberately NO identity config
    (home / "f.txt").write_text("x", encoding="utf-8")
    assert libgit.commit(home, "first", routines_home=None).status == "committed"
    r = libgit.git(home, "log", "-1", "--format=%an <%ae>")
    assert r.stdout.strip() == "routine-scheduler <noreply@routine-scheduler.local>"


def test_ensure_library_refuses_to_reinit_a_repo_that_lost_its_git(tmp_path):
    """Re-initialising discarded the history (844 commits on the live instance), overwrote the
    real `.gitignore` with the two-line seed one, and then committed and PUSHED the runtime state
    that `.gitignore` existed to exclude. A loud refusal beats a silent rewrite.
    """
    lib = tmp_path / "lib"
    library.ensure_library(lib)
    (lib / "utils" / "keeper").mkdir(parents=True)
    (lib / "utils" / "keeper" / "main.py").write_text("# mine\n", encoding="utf-8")
    (lib / ".gitignore").write_text(".active/\nINDEX.md\n.venv/\n", encoding="utf-8")
    subprocess.run(["rm", "-rf", str(lib / ".git")], check=True)

    library.ensure_library(lib)

    assert not (lib / ".git").exists()                                  # no re-init
    assert (lib / "utils" / "keeper" / "main.py").exists()              # nothing swept
    assert ".active/" in (lib / ".gitignore").read_text(encoding="utf-8")   # not overwritten


def test_ensure_library_clones_its_remote_into_an_empty_bind_mount(tmp_path):
    """A container's library is an EMPTY directory at first boot — the bind mount exists before
    anything is in it. The clone was attempted only when the path did not exist at all, so a
    configured remote was never cloned there: a fresh repo was initialised beside it instead,
    with no history in common with the remote it then pushes to."""
    remote = tmp_path / "remote.git"
    seed = tmp_path / "seed"
    library.ensure_library(seed)
    (seed / "kept.md").write_text("from the remote\n", encoding="utf-8")
    libgit.commit(seed, "a library with history", routines_home=None)
    subprocess.run(["git", "clone", "-q", "--bare", str(seed), str(remote)], check=True)
    lib = tmp_path / "mounted"
    lib.mkdir()                                            # what a fresh bind mount leaves

    library.ensure_library(lib, remote=str(remote))

    assert (lib / "kept.md").read_text(encoding="utf-8") == "from the remote\n"
    assert _git(lib, "log", "-1", "--format=%s").strip() == "a library with history"


#: EMPTY, and C1.10 is finished. The set held the pass-throughs the first increment left to be
#: judged before the move was repeated — `docs.py:git_commit` (3 call sites) and
#: the util library's `git_commit` (3). Both are converted and deleted, so from here the test below
#: is a plain prohibition: no forwarder may stand in front of the primitive at all. The set
#: stays here rather than being removed, because it is the shrink-only ratchet that refuses a
#: re-introduction — an empty frozenset cannot grow without a deliberate edit a reviewer sees.
COMMIT_FORWARDERS_HELD_BACK: frozenset[str] = frozenset()


def _commit_forwarders() -> set[str]:
    """Every module-level function whose WHOLE body is `return libgit.commit(...)`."""
    found = set()
    for path in sorted(SRC.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if not isinstance(node, ast.FunctionDef):
                continue
            body = [s for s in node.body
                    if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
            if len(body) != 1 or not isinstance(body[0], ast.Return):
                continue
            call = body[0].value
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "commit"
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id == "libgit"):
                found.add(f"{path.relative_to(SRC).as_posix()}:{node.name}")
    return found


def test_no_pass_through_forwarder_stands_in_front_of_libgit_commit():
    """C1.10: every git write goes through `libgit.commit` — the per-repo lock, the stale-lock
    clearance, the SIGTERM-first timeout and the `commit_failed` health event are all in there,
    and a call site that cannot see which primitive it reached cannot be reasoned about.
    """
    extra = sorted(_commit_forwarders() - COMMIT_FORWARDERS_HELD_BACK)
    assert not extra, (
        f"pass-through commit forwarder(s) {extra}: call `libgit.commit(home, message, "
        "routines_home=…, paths=…)` at the call site and delete the wrapper (C1.10). "
        "A wrapper C1.10 has not converted yet belongs in COMMIT_FORWARDERS_HELD_BACK.")
    converted = sorted(COMMIT_FORWARDERS_HELD_BACK - _commit_forwarders())
    assert not converted, (
        f"{converted} no longer exists — drop it from COMMIT_FORWARDERS_HELD_BACK. The set is "
        "shrink-only, or a converted wrapper could quietly come back.")


def test_the_library_write_endpoints_commit_the_subjects_they_always_did(tmp_path):
    """"Keeping each message" is the conversion's hard requirement, so the subjects are pinned
    where a reader can see them: history is how the library's writes are read back, and a
    normalised or re-worded subject is an unreadable `git log` nobody notices until they need it.
    """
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
        # a REAL change: an identical body stages nothing, `commit` answers "clean", and the
        # subject this test exists to pin never reaches the log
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


def test_ensure_library_still_creates_one_over_a_populated_but_never_used_dir(tmp_path):
    """A dir with content but no dispatcher was never a library — a seed copy, a restore in
    progress, a fixture. It still gets initialised, or a first boot could never complete."""
    lib = tmp_path / "fresh"
    (lib / "permissions").mkdir(parents=True)
    (lib / "permissions" / "memory.md").write_text("# permission: memory — x\n", encoding="utf-8")
    library.ensure_library(lib)
    assert (lib / ".git").is_dir()
    assert (lib / "permissions" / "memory.md").exists()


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
