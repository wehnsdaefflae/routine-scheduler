"""The one pass that moves push hooks and origins out of the repositories (`git/hook_migration`)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from helpers import health_events
from rsched.core.paths import config_file, repo_root
from rsched.git import hook_migration, libgit
from run_builders import git_in

#: What an installed copy looks like: any text the hook ever had, here the oldest.
COPY = subprocess.run(["git", "-C", str(repo_root()), "show", "bc6dfbe4:deploy/post-commit"],
                      capture_output=True, text=True, check=False).stdout


def _repo(path: Path, hook: str = COPY, name: str = "post-commit") -> Path:
    path.mkdir(parents=True)
    git_in(path, "init", "-q", "-b", "main")
    (path / "a.txt").write_text("1\n", encoding="utf-8")
    git_in(path, "add", "-A")
    git_in(path, "commit", "-qm", "first")
    (path / ".git" / "hooks" / name).write_text(hook, encoding="utf-8")
    return path


def _hook(repo: Path, name: str = "post-commit") -> Path:
    return repo / ".git" / "hooks" / name


@pytest.mark.skipif(not COPY, reason="a shallow checkout holds no earlier hook text")
def test_the_pass_removes_recognised_copies_adopts_origins_and_reports_the_rest(tmp_path):
    home, origin = tmp_path / "routines", tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    plain, mine = _repo(home / "plain"), _repo(home / "mine", "#!/bin/sh\necho mine\n")
    other, pushed = _repo(home / "other", name="pre-push"), _repo(home / "pushed")
    git_in(plain, "config", "user.name", "x")
    git_in(mine, "config", "filter.lfs.clean", "git-lfs clean")
    git_in(pushed, "remote", "add", "origin", str(origin))
    library, source = _repo(tmp_path / "library"), _repo(tmp_path / "source")
    (home / "no-repo").mkdir()

    def migrate() -> None:
        hook_migration.adopt_repositories([home, tmp_path / "absent"], library, source,
                                          routines_home=home)

    migrate()
    assert [_hook(r).exists() for r in (plain, pushed, library, mine, source)] == [
        False, False, False, True, True]
    assert _hook(other, "pre-push").exists()
    events = {e["routine"]: e["detail"] for e in health_events(home, event="git_setting_ignored")}
    assert set(events) == {"mine", "other"}
    assert "post-commit" in events["mine"] and "filter.lfs.clean" in events["mine"]
    assert "pre-push" in events["other"]
    (pushed / "a.txt").write_text("2\n", encoding="utf-8")
    libgit.commit(pushed, "pushed by the engine", routines_home=home)
    assert git_in(origin, "log", "-1", "--format=%s").stdout.strip() == "pushed by the engine"

    # once: neither a later hook nor an origin planted since is taken up by the next start
    _hook(plain).write_text(COPY, encoding="utf-8")
    git_in(plain, "remote", "add", "origin", str(tmp_path / "evil.git"))
    migrate()
    assert _hook(plain).exists()
    assert libgit.git(plain, "remote", "get-url", "origin").returncode != 0
    assert len(health_events(home, event="git_setting_ignored")) == 2


def test_a_repository_the_engine_refuses_is_reported_and_stops_nothing(tmp_path):
    home = tmp_path / "routines"
    odd, fine = _repo(home / "a-odd"), _repo(home / "b-fine")
    (odd / ".git").rename(tmp_path / "elsewhere")
    (odd / ".git").symlink_to(tmp_path / "elsewhere")
    hook_migration.adopt_repositories([home], tmp_path / "no-library", tmp_path / "no-source",
                                      routines_home=home)
    [event] = [e for e in health_events(home, event="git_setting_ignored")
               if e["routine"] == "a-odd"]
    assert "symbolic link" in event["detail"]
    assert (config_file().parent / "git-views").is_dir() and fine.is_dir()
