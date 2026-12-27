"""Builders for the deploy STATE inventory: the inventory's own arrays as bash reads them, a minimal
instance home, the environment the scripts run under, a bundle run and what an archive carries.

`instance_home`, `INSTANCE_PATHS` and `EXCLUDED` are ONE fact in three shapes: the home holds a file
for each exclude rule, the instance file declares its workspace, and the set names the files that must
not survive, so they change together.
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
#: The instance file of a host with one project workspace.
INSTANCE_PATHS = """# this host's project workspace
carry   git-repos/project-a          # pushed work travels too
exclude git-repos/project-a/apps
exclude git-repos/project-a/venv
"""


def inventory() -> dict[str, list[str]]:
    """The PRODUCT's arrays, as bash itself reads them (comments and quoting included), whatever
    instance file the checkout under test holds."""
    script = ('source "$1"; for name in ' + " ".join(LISTS) + '; do declare -n list="$name"; '
              'for item in "${list[@]}"; do printf "%s\\t%s\\n" "$name" "$item"; done; '
              "unset -n list; done")
    out = subprocess.run(["bash", "-c", script, "bash", str(DEPLOY / "state-paths.sh")],
                         capture_output=True, text=True, check=True,
                         env={**os.environ, "RSCHED_STATE_PATHS_FILE": os.devnull}).stdout
    found: dict[str, list[str]] = {name: [] for name in LISTS}
    for line in out.splitlines():
        name, _, item = line.partition("\t")
        found[name].append(item)
    return found


def instance_home(root: Path) -> Path:
    """A minimal instance: every required home, one optional one, the workspace its
    instance file names, and one file of each kind the excludes drop — at the depth and in the home
    it is meant for."""
    home = root / "home"
    _instance_file(home).parent.mkdir(parents=True, exist_ok=True)
    _instance_file(home).write_text(INSTANCE_PATHS, encoding="utf-8")
    for rel in inventory()["STATE_PATHS_REQUIRED"]:
        (home / rel).mkdir(parents=True)
        (home / rel / "data.txt").write_text(rel, encoding="utf-8")
    files = {
        ".credentials/openrouter.env": "KEY=x",
        "git-repos/project-a/src/keep.py": "",
        "git-repos/project-a/secrets/token": "",
        "git-repos/project-a/apps/member/compose.yml": "",   # anchored exclude
        "git-repos/project-a/venv/lib/site.py": "",          # anchored exclude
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


EXCLUDED = {"git-repos/project-a/apps/member/compose.yml",
            "git-repos/project-a/venv/lib/site.py",
            "routines/r1/.venv/bin/python",
            "routines/r1/__pycache__/m.cpython-312.pyc",
            "routines/r1/scripts/tool.pyc",
            "chrome-profile/SingletonLock"}


def _instance_file(home: Path) -> Path:
    """Where the instance at `home` keeps its inventory entries: beside the home, never in it."""
    return home.parent / "state-paths.instance"


def script_env(home: Path) -> dict[str, str]:
    """This process's environment with `home` as HOME, that instance's own inventory file (none when
    it has none), backup settings that name no target, and no other RSCHED_ setting."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("RSCHED_")}
    own = _instance_file(home)
    return {**env, "HOME": str(home), "RSCHED_BACKUP_SETTINGS_FILE": os.devnull,
            "RSCHED_STATE_PATHS_FILE": str(own) if own.exists() else os.devnull}


def run_bundle(home: Path, out: Path) -> subprocess.CompletedProcess:
    """`deploy/bundle.sh` over the instance at `home`, writing the archive `out`."""
    return subprocess.run(["bash", str(DEPLOY / "bundle.sh"), str(out)], env=script_env(home),
                          capture_output=True, text=True, timeout=120, check=False)


def archive_files(archive: Path) -> set[str]:
    """Every file and symlink the archive holds (directories are implied by their contents)."""
    with tarfile.open(archive) as tar:
        return {m.name for m in tar.getmembers() if m.isfile() or m.issym()}
