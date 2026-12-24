"""A library repo laid down whole from the repo's seeds, git-initialised — the template the
browser suite and the lint and goal-retirement tests start from."""

from __future__ import annotations

import shutil
from pathlib import Path

from rsched.core.paths import repo_root
from rsched.git import libgit
from rsched.library.bootstrap import SEED_DOC_KINDS


def seed_libraries(home: Path) -> None:
    """Every SEED_DOC_KINDS kind, the playbooks/ subfolders and utils/, committed. The `gu`
    dispatcher is installed by utils_lib.ensure_library on first use."""
    seed = repo_root() / "library-seed"
    home.mkdir(parents=True, exist_ok=True)
    for kind, pattern in SEED_DOC_KINDS:
        (home / kind).mkdir(exist_ok=True)
        for f in sorted((seed / kind).glob(pattern)):
            shutil.copy(f, home / kind / f.name)
    # playbooks are subfolders (MAIN.md + detail files) and utils are directories: whole trees
    for src, dest in ((seed / "playbooks", home / "playbooks"),
                      (repo_root() / "util-seed" / "utils", home / "utils")):
        dest.mkdir(exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dest, dirs_exist_ok=True)
    if not (home / ".git").is_dir():
        libgit.init_repo(home, first_commit="seed library repo")
    else:
        libgit.commit(home, "seed library repo", routines_home=None)
        libgit.install_push_hook(home)
