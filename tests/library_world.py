"""A library and the routines that copy from it, in git, for the library-watch tests: the
world, a signature that breaks, and the git call that builds it."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import yaml

from helpers import util_src


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
                        "PATH": "/usr/bin:/bin", "HOME": str(repo)})


def build_world(tmp_path, monkeypatch):
    """A library repo with one holder routine — the world both drift suites resolve against."""
    monkeypatch.setattr("rsched.secrets.secrets.load_secrets", dict)
    lib, routines = tmp_path / "lib", tmp_path / "routines"
    for sub in ("utils", "permissions", "rules"):
        (lib / sub).mkdir(parents=True)
    (routines / ".control").mkdir(parents=True)
    (lib / "utils" / "sig").mkdir()
    (lib / "utils" / "sig" / "main.py").write_text(util_src("sig"), encoding="utf-8")
    (routines / "holder").mkdir()
    (routines / "holder" / "routine.yaml").write_text(yaml.safe_dump(
        {"description": "t", "permissions": [], "rules": [],
         "capabilities": {"utils": ["sig"]}}), encoding="utf-8")
    _git(lib, "init", "-q", "-b", "main")
    _git(lib, "add", "-A")
    _git(lib, "commit", "-qm", "initial")
    server = SimpleNamespace(libraries_home=lib, permissions_home=lib / "permissions",
                             rules_home=lib / "rules", routines_home=routines, machines={})
    return server, lib, routines


def _break_sig(lib) -> None:
    (lib / "utils" / "sig" / "main.py").write_text(util_src("sig", secrets="NEW_PIN"),
                                                   encoding="utf-8")
    _git(lib, "add", "-A")
    _git(lib, "commit", "-qm", "sig: require a PIN")
