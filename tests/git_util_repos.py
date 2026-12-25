"""The `git` util (`util-seed/utils/git`) called the way a run calls it, and the throwaway
repositories its tests call it on."""

from __future__ import annotations

import json
import signal
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from seed_utils import load_seed_util

#: Fixture commits are made as someone, whatever this machine's git configuration says.
TESTER = ("-c", "user.name=Tester", "-c", "user.email=tester@example.invalid")


@dataclass(frozen=True)
class Answer:
    code: int
    out: str
    err: str

    @property
    def json(self) -> dict:
        return json.loads(self.out)


class GitUtil:
    """`gu git …` in-process: argv in; exit code, stdout and stderr back."""

    def __init__(self, module: ModuleType, monkeypatch, capsys):
        self.module, self._monkeypatch, self._capsys = module, monkeypatch, capsys

    def __call__(self, *argv: object) -> Answer:
        self._monkeypatch.setattr(sys, "argv", ["main.py", *map(str, argv)])
        self._capsys.readouterr()
        try:
            code = self.module.main()
        except SystemExit as exc:          # argparse's own exit
            code = exc.code
        out, err = self._capsys.readouterr()
        return Answer(code, out, err)


def called_git_util(monkeypatch, capsys) -> Iterator[GitUtil]:
    """The body of a module's `gu_git` fixture: the util on a machine whose git configuration
    names no author, with the SIGTERM handler its `main` installs undone after."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    before = signal.getsignal(signal.SIGTERM)
    yield GitUtil(load_seed_util("git"), monkeypatch, capsys)
    signal.signal(signal.SIGTERM, before)


def git(repo: Path, *args: str) -> str:
    """One fixture git command that has to succeed; its stdout, stripped."""
    done = subprocess.run(["git", "-C", str(repo), *TESTER, *args],
                          capture_output=True, text=True, check=True)
    return done.stdout.strip()


def write(repo: Path, **files: str) -> None:
    """Write `name=text` as `name.txt` in the work tree."""
    for name, text in files.items():
        (repo / f"{name}.txt").write_text(text, encoding="utf-8")


def commit(repo: Path, message: str, **files: str) -> str:
    """Write `files`, commit everything, and return the new tip."""
    write(repo, **files)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", message)
    return git(repo, "rev-parse", "HEAD")


def make_repo(path: Path, **files: str) -> Path:
    """A repository on `main` with one commit, "base"."""
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    commit(path, "base", **(files or {"f": "base\n"}))
    return path


def make_origin(tmp_path: Path, **files: str) -> tuple[Path, Path]:
    """(a bare origin holding "base", a clone of it)."""
    seed = make_repo(tmp_path / "seed", **files)
    origin = tmp_path / "origin.git"
    git(tmp_path, "clone", "-q", "--bare", str(seed), str(origin))
    return origin, clone_of(origin, tmp_path / "mine")


def clone_of(origin: Path, path: Path) -> Path:
    git(origin.parent, "clone", "-q", str(origin), str(path))
    return path


def install_hook(repo: Path, name: str, script: str) -> None:
    hook = repo / ".git" / "hooks" / name
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\n" + script, encoding="utf-8")
    hook.chmod(0o755)
