"""The util library on disk: a git repo of PEP 723 scripts at `utils/<name>/main.py` with the
`gu` dispatcher at its root, through which utils call each other. This module bootstraps the
repo and reads, writes and removes util files; it works on an empty library. A library that
once worked and has lost its `.git` is damaged, never fresh, and is refused rather than
re-initialised; a util file is replaced or removed atomically, because another run may be
executing it.
"""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

from rsched.core.ids import is_slug
from rsched.core.paths import atomic_write, repo_root
from rsched.git import libgit

log = logging.getLogger(__name__)

GITIGNORE = "__pycache__/\n*.pyc\n"

#: Dir-name prefix RESERVED for a util candidate being selftested out of the live path: a
#: real util under a throwaway slug, so its siblings, declarations and jail are the real ones.
#: Every discovery surface hides the prefix and `write_util` refuses it as a util name, or an
#: author could hide a util from the catalog by naming it one.
STAGING_PREFIX = "staging--"


def ensure_library(home: Path, *, remote: str = "") -> None:
    """Create the util library if absent: directory, dispatcher and git repo. With `remote`
    set and no library yet — no directory, or an EMPTY one, which is what a container's bind
    mount is at first boot — it is cloned; otherwise, or when the clone fails, initialised
    empty.

    A tree with a `gu` dispatcher but no `.git` is a repo that lost its history: only this
    function installs `gu`, so its presence means a repo existed. Re-initialising it would
    discard the history and commit — and, through the push hook, publish — runtime state the
    real `.gitignore` excluded, so it is logged and left alone. A directory someone populated
    but never ran this against has no dispatcher and is still a fresh tree.
    """
    if home.exists() and (home / ".git").exists():
        _install_dispatcher(home)
        return
    if (home / "gu").exists():
        log.error("library at %s has a dispatcher but no .git — it is a repo that lost its "
                  "history, not a fresh tree, so it will NOT be re-initialised (that would "
                  "discard the history and push runtime state). Restore the repo from a backup "
                  "or its remote, or `git init` it by hand if you really want a new one.", home)
        return
    home.parent.mkdir(parents=True, exist_ok=True)
    # git clones into an empty directory as readily as into a missing one
    if remote and (not home.exists() or (home.is_dir() and not any(home.iterdir()))):
        r = libgit.git(home.parent, "clone", "--quiet", remote, str(home), timeout=120)
        if r.returncode == 0:
            for key, val in libgit.IDENTITY_PAIRS:
                libgit.git(home, "config", key, val)
            _install_dispatcher(home)
            return
    home.mkdir(parents=True, exist_ok=True)
    (home / "utils").mkdir(exist_ok=True)
    (home / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    _install_dispatcher(home)
    libgit.init_repo(home, remote=remote, first_commit="init util library")


def _install_dispatcher(home: Path) -> None:
    """Install the tracked `gu` dispatcher (`util-seed/gu`) and the push hook — never over an
    existing dispatcher: a library root carrying its own `gu` keeps it.
    """
    gu = home / "gu"
    if not gu.exists():
        shutil.copyfile(repo_root() / "util-seed" / "gu", gu)
        gu.chmod(0o755)  # the dispatcher is a shared executable by design
    libgit.install_push_hook(home)


def util_dir(home: Path, name: str) -> Path:
    return home / "utils" / name


def exists(home: Path, name: str) -> bool:
    return util_dir(home, name).joinpath("main.py").is_file()


def read_util(home: Path, name: str) -> str | None:
    """The util's source, or None when the library has no such util."""
    p = util_dir(home, name) / "main.py"
    return p.read_text(encoding="utf-8") if p.is_file() else None


def write_util_file(home: Path, name: str, content: str) -> None:
    """Write `utils/<name>/main.py` atomically, so a run executing this util meanwhile reads
    the old or the new file whole.
    """
    if not is_slug(name):   # backstop — a non-slug would write OUTSIDE utils/
        raise ValueError(f"invalid util name {name!r}")
    d = util_dir(home, name)
    d.mkdir(parents=True, exist_ok=True)
    atomic_write(d / "main.py", content)


def remove_util_file(home: Path, name: str) -> None:
    """Delete a util's whole `<name>/` dir. The caller commits, so it stays recoverable from
    git history; whether anything still calls the util is the caller's question too.
    """
    if not is_slug(name):   # backstop — a non-slug would delete OUTSIDE utils/
        raise ValueError(f"invalid util name {name!r}")
    d = util_dir(home, name)
    if not d.exists():
        return
    # Rename aside, then delete: the dir vanishes atomically for a concurrent reader, never
    # as a half-emptied tree. The dotted aside name is invisible to the catalog and outside
    # the scoped `git add`.
    aside = d.with_name(f".{d.name}.removing.{os.getpid()}")
    try:
        d.rename(aside)
    except OSError:
        shutil.rmtree(d, ignore_errors=True)
        return
    shutil.rmtree(aside, ignore_errors=True)


def was_deleted(home: Path, name: str) -> bool:
    """Whether `utils/<name>/main.py` was ever DELETED in the library's git history — what
    the never-recreate rule and the boot seed sync key off.
    """
    return libgit.path_was_deleted(home, f"utils/{name}/main.py")
