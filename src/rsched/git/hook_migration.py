"""One-shot: hand the engine what the repositories themselves used to decide.

MIGRATION(expires=2027-01-16): each repository's present `origin` becomes the engine's
(`ownview`), the installed copies of `deploy/post-commit` go, and whatever else a repository's
hooks and config say is reported, because the engine no longer reads it. It runs ONCE: an origin
that appears later was written by a run, and only the operator may accept it.
"""

from __future__ import annotations

import hashlib
import logging
import subprocess
from collections.abc import Iterable
from pathlib import Path

from rsched.core.paths import atomic_write, config_file
from rsched.health.log import log_health_event

from . import libgit, ownview

log = logging.getLogger("rsched.git.hook_migration")

#: Beside the views: written when the pass is over, so the next start does nothing.
_DONE = "repositories-adopted"

#: sha256 of every text `deploy/post-commit` ever had: a hook file that is one of these is a copy.
_COPIES = frozenset({
    "0bf979523ff9f956edc3c483df59e1255bfe930f17ccc558fbfddda16b808baa",
    "1244668d8566ae00405be940f20efbe054525463316ed342cfbd4b8f7ac672ab",
    "5ddebce5f9724052da835ce38fda2c72c3a44f543471af13ef2c530451ef7e18",
    "9f6db7b58f4a6126afad0a78303d6ee2022036d68f9a6b86c05e7ce9c1c9e74c",
    "b1096f3aff5c645144d9833ccc53de4110f927c62567a897607d52b7f66e7a62",
})

#: Local settings whose loss changes nothing: git's own defaults, and what the engine supplies.
_ORDINARY = ("core.repositoryformatversion", "core.filemode", "core.bare", "core.ignorecase",
             "core.logallrefupdates", "user.", "remote.origin.url", "remote.origin.fetch",
             "branch.")


def adopt_repositories(homes: Iterable[Path], library: Path, source: Path, *,
                       routines_home: Path) -> None:
    """Migrate every repository directly under `homes`, the library, and the scheduler's own
    `source` checkout, whose hook stays: people and jailed sessions commit there.
    """
    done = config_file().parent / ownview.VIEWS_DIR / _DONE
    if done.exists():
        return
    repos = [d for home in homes if home.is_dir() for d in sorted(home.iterdir())]
    for repo in (*repos, library, source):
        if not (repo / ".git").exists():
            continue
        try:
            _adopt(repo, routines_home, keep_hook=repo == source)
        except (OSError, ownview.RefusedError, subprocess.TimeoutExpired) as exc:
            log.warning("git migration: %s was left as it is: %s", repo, exc)
            _report(repo, routines_home, f"the engine cannot take over this repository: {exc}")
    atomic_write(done, "")


def _adopt(repo: Path, routines_home: Path, *, keep_hook: bool) -> None:
    view = ownview.open_view(repo)
    origin = libgit.origin_in(view.repo_config)
    if origin and not libgit.origin_in(view.config):
        libgit.set_origin(repo, origin)
        log.warning("git migration: %s is pushed to %s", repo, libgit.without_login(origin))
    if keep_hook:
        return
    ignored = []
    hooks = view.common / "hooks"
    for hook in sorted(hooks.iterdir()) if hooks.is_dir() else []:
        if hook.suffix == ".sample" or not hook.is_file():
            continue
        if (hook.name == "post-commit" and not hook.is_symlink()
                and hashlib.sha256(hook.read_bytes()).hexdigest() in _COPIES):
            hook.unlink()
            log.warning("git migration: removed the installed push hook %s", hook)
        else:
            ignored.append(f"the hook {hook}")
    names = libgit.git(Path("/"), "config", "--file", str(view.repo_config), "--name-only",
                       "--list").stdout.split("\n")
    ignored += [f"the setting {name}" for name in sorted({n for n in names if n})
                if not name.startswith(_ORDINARY)]
    if ignored:
        _report(repo, routines_home, "left in place, but the engine's own git calls no longer "
                f"follow {', '.join(ignored)}")


def _report(repo: Path, routines_home: Path, detail: str) -> None:
    log_health_event(routines_home, "git_setting_ignored", routine=repo.name, run_id="",
                     detail=detail, repo=str(repo))
