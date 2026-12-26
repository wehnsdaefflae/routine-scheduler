"""The library repository the daemon ensures at boot: created where there never was one, cloned from its
remote into an empty directory, and never started over where one has lost its history."""

from __future__ import annotations

import subprocess

from rsched.git import libgit
from rsched.utils import library
from run_builders import git_in


def test_ensure_library_refuses_to_reinit_a_repo_that_lost_its_git(tmp_path):
    """Re-initialising would discard the history, replace the real `.gitignore` with the seed one
    and then push the runtime state that file exists to exclude."""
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
    """A container's library is an EMPTY directory at first boot, not an absent one. A fresh
    repository there would share no history with the remote it then pushes to."""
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
    assert git_in(lib, "log", "-1", "--format=%s").stdout.strip() == "a library with history"


def test_ensure_library_still_creates_one_over_a_populated_but_never_used_dir(tmp_path):
    """A dir with content but no dispatcher was never a library — a seed copy, a restore in
    progress, a fixture. It still gets initialised, or a first boot could never complete."""
    lib = tmp_path / "fresh"
    (lib / "permissions").mkdir(parents=True)
    (lib / "permissions" / "memory.md").write_text("# permission: memory — x\n", encoding="utf-8")
    library.ensure_library(lib)
    assert (lib / ".git").is_dir()
    assert (lib / "permissions" / "memory.md").exists()
