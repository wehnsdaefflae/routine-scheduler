"""Builders for the deploy STATE inventory: where the deploy scripts live, the inventory's own
arrays as bash reads them, a minimal instance home holding one file of every kind the excludes
drop, what that home's excluded set is, the environment the scripts run under, a bundle run and
the files an archive carries.

Six test modules imported these from `test_deploy_state`, which made one test file the owner of
every backup and bundle suite's builders; a private helper of one test file should not have a
second owner (D256). Their own module rather than `tests/support/helpers.py`, which sits at 307 of the
350-line bar and carries none of this subject's imports (yaml, tarfile, a bash subprocess).

`_home` and `EXCLUDED` are ONE fact in two shapes and have to move together: the home writes a
file for each exclude rule and the set names the ones that must not survive, so a change to
either without the other is a test that proves nothing. `_lists` comes with them because `_home`
is built from the inventory's own arrays rather than from a list repeated here — that is what
makes the fixture follow `deploy/state-paths.sh` instead of drifting from it.

What stayed in `test_deploy_state`: `_binds` and the compose-file constants, which only its own
assertions read.
"""

from __future__ import annotations

import os
import subprocess
import tarfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEPLOY = REPO / "deploy"
LISTS = ("STATE_PATHS_REQUIRED", "STATE_PATHS_OPTIONAL", "STATE_PATHS_NOT_CARRIED",
         "STATE_EXCLUDES")


def _lists() -> dict[str, list[str]]:
    """The inventory's arrays, as bash itself reads them (comments and quoting included)."""
    script = ('source "$1"; for name in ' + " ".join(LISTS) + '; do declare -n list="$name"; '
              'for item in "${list[@]}"; do printf "%s\\t%s\\n" "$name" "$item"; done; '
              "unset -n list; done")
    out = subprocess.run(["bash", "-c", script, "bash", str(DEPLOY / "state-paths.sh")],
                         capture_output=True, text=True, check=True).stdout
    found: dict[str, list[str]] = {name: [] for name in LISTS}
    for line in out.splitlines():
        name, _, item = line.partition("\t")
        found[name].append(item)
    return found


def _home(root: Path) -> Path:
    """A minimal instance: every required home, one optional one, and one file of each kind
    STATE_EXCLUDES drops — at the depth and in the home it is meant for."""
    home = root / "home"
    for rel in _lists()["STATE_PATHS_REQUIRED"]:
        (home / rel).mkdir(parents=True)
        (home / rel / "data.txt").write_text(rel, encoding="utf-8")
    files = {
        ".credentials/openrouter.env": "KEY=x",
        "git-repos/LLMSecTest_agentic/src/keep.py": "",
        "git-repos/LLMSecTest_agentic/secrets/token": "",
        "git-repos/LLMSecTest_agentic/apps/member/compose.yml": "",   # anchored exclude
        "git-repos/LLMSecTest_agentic/venv/lib/site.py": "",          # anchored exclude
        "routines/r1/.venv/bin/python": "",                           # bare-name excludes
        "routines/r1/__pycache__/m.cpython-312.pyc": "",
        "routines/r1/scripts/tool.pyc": "",
        "routines/r1/apps/kept.txt": "",       # `apps` is excluded in the workspace only
    }
    for rel, text in files.items():
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / rel).write_text(text, encoding="utf-8")
    # Chrome's lock is a DANGLING symlink naming the host and pid that hold the profile
    (home / "chrome-profile/Default").mkdir(parents=True)
    (home / "chrome-profile/Default/Cookies").write_text("", encoding="utf-8")
    (home / "chrome-profile/SingletonLock").symlink_to("buildhost-4242")
    return home


EXCLUDED = {"git-repos/LLMSecTest_agentic/apps/member/compose.yml",
            "git-repos/LLMSecTest_agentic/venv/lib/site.py",
            "routines/r1/.venv/bin/python",
            "routines/r1/__pycache__/m.cpython-312.pyc",
            "routines/r1/scripts/tool.pyc",
            "chrome-profile/SingletonLock"}


def _env(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("RSCHED_")}
    return {**env, "HOME": str(home)}


def _bundle(home: Path, out: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(DEPLOY / "bundle.sh"), str(out)], env=_env(home),
                          capture_output=True, text=True, timeout=120, check=False)


def _tar_files(archive: Path) -> set[str]:
    """Every file and symlink the archive holds (directories are implied by their contents)."""
    with tarfile.open(archive) as tar:
        return {m.name for m in tar.getmembers() if m.isfile() or m.issym()}
