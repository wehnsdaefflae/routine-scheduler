"""The engine's own view of a repository a run can write.

A jailed command may write anything under `<repo>/.git`, and git executes what a repository's
config and hooks name. So an engine-side git never reads either: it works on the repository's
real HEAD, index, objects and refs, but its COMMON DIR — where git looks for config, hooks and
remotes — is a VIEW in the instance's config dir, which no run can be granted. A view holds the
engine's own `config`, whose `origin` is the only place an engine-side push goes, and links to
the repository's data. Nothing is checked and then trusted, so there is no window to race.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from rsched.core.paths import config_file, repo_root

from . import indexlock

#: The directory beside `config.yaml` that holds the views.
VIEWS_DIR = "git-views"
#: What a view is called until it is whole, and the age past which nobody is still making it.
_UNFINISHED = ".new-"
_UNFINISHED_S = 3600
#: The engine's hooks directory: git runs `post-commit` from here, always the current text.
HOOKS_DIR = repo_root() / "deploy"
#: Holds the `git` that git's own children resolve to (its header says why).
GUARD_DIR = Path(__file__).with_name("guard")

#: What a new view's `config` says; `origin` is added by `libgit.set_origin`.
_CONFIG = ("[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = false\n"
           "\tlogallrefupdates = true\n")
#: The repository data a view links to. `info/attributes`, `remotes/`, `branches/`, `modules/` and
#: `config.worktree` are absent on purpose: git takes settings from them.
_LINKED = ("HEAD", "index", "objects", "refs", "packed-refs", "logs", "worktrees", "shallow",
           "info/exclude")
#: The directories of a common dir in which git rewrites files, following a link to do it. The git
#: dir of a linked worktree is one of `worktrees`.
_WRITTEN = frozenset({"logs", "objects", "refs", "sequencer", "worktrees"})
#: Settings that outrank every config file, in children too.
_SETTINGS = {
    "core.hooksPath": str(HOOKS_DIR),
    "core.fsmonitor": "false",
    "protocol.ext.allow": "never",          # a transport that is a command line
    "push.recurseSubmodules": "no",
    "safe.bareRepository": "explicit",      # a directory shaped like a repository is not one
    "submodule.recurse": "false",
}
#: Never inherited from the daemon's environment: each would point git at another repository or
#: outrank the settings above (`git rev-parse --local-env-vars`, and the namespace).
_DROPPED = frozenset({
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_CONFIG", "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS", "GIT_DIR", "GIT_EXEC_PATH", "GIT_GRAFT_FILE",
    "GIT_IMPLICIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_INTERNAL_SUPER_PREFIX", "GIT_NAMESPACE",
    "GIT_NO_REPLACE_OBJECTS", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX", "GIT_REPLACE_REF_BASE",
    "GIT_SHALLOW_FILE", "GIT_WORK_TREE"})
#: Commands that make or ask about a repository instead of working in one.
_OUTSIDE = frozenset({"init", "clone", "ls-remote"})


class RefusedError(Exception):
    """Why the engine runs no git here; the message is one line."""


@dataclass(frozen=True)
class View:
    """One repository as the engine opens it: its work tree, the git dir of that work tree, the
    common dir the repository really has, and the engine's stand-in for it.
    """

    root: Path
    gitdir: Path
    common: Path
    path: Path

    @property
    def config(self) -> Path:
        """The engine's config for this repository."""
        return self.path / "config"

    @property
    def repo_config(self) -> Path:
        """The repository's own config, which only jailed and by-hand gits read."""
        return self.common / "config"


def open_view(home: Path) -> View:
    """The view of the repository rooted at `home`, made on first use. Raises `RefusedError`
    where none is, where `.git` leads git somewhere other than its own repository, and
    where the view cannot be made.
    """
    repo = indexlock.locate(home)
    if repo is None:
        raise RefusedError(f"not a git repository: {home}")
    common = _common_dir(repo)
    _refuse_links(common)
    path = _path_of(common)
    if not path.is_dir():
        try:
            _create(path, common)
        except OSError as exc:
            raise RefusedError(f"the engine's own config for it cannot be written: {exc}") from exc
    if (common / "refs").is_dir():          # git cannot create a directory through its link
        with contextlib.suppress(OSError):
            (common / "logs").mkdir(exist_ok=True)
    return View(repo.root, repo.gitdir, common, path)


def environment(home: Path, args: tuple[str, ...]) -> dict[str, str]:
    """The whole environment of one engine-side `git -C home <args>`. Raises `RefusedError`."""
    env = {k: v for k, v in os.environ.items()
           if k not in _DROPPED and not k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))}
    env["GIT_CONFIG_COUNT"] = str(len(_SETTINGS))
    for n, (key, value) in enumerate(_SETTINGS.items()):
        env[f"GIT_CONFIG_KEY_{n}"], env[f"GIT_CONFIG_VALUE_{n}"] = key, value
    if args[:1] and (args[0] in _OUTSIDE or args[:2] == ("config", "--file")):
        return env
    view = open_view(home)
    return env | {"GIT_DIR": str(view.gitdir), "GIT_COMMON_DIR": str(view.path),
                  "GIT_WORK_TREE": str(view.root), "GIT_EXEC_PATH": str(GUARD_DIR),
                  "RSCHED_GIT": shutil.which("git") or "git"}


def forget(home: Path) -> None:
    """Drop the view of a repository about to be created at `home`: one that stood there before
    must not hand its origin on.
    """
    shutil.rmtree(_path_of(Path(home).resolve() / ".git"), ignore_errors=True)


def prune() -> None:
    """Drop every view whose repository's directory is gone, and what a killed `_create` left.
    A view holds the operator's origin, so gone means that the directory's own parent is there
    and holds something: under an unmounted disk nothing is known.
    """
    with contextlib.suppress(OSError):
        for path in _views_home().iterdir():
            if path.is_symlink() or not path.is_dir():
                continue
            if path.name.startswith(_UNFINISHED):
                stale = time.time() - path.stat().st_mtime > _UNFINISHED_S
            else:
                stale = _is_gone(path)
            if stale:
                shutil.rmtree(path, ignore_errors=True)


def _is_gone(path: Path) -> bool:
    try:
        root = (path / "HEAD").readlink().parent.parent
        return not os.path.lexists(root) and any(root.parent.iterdir())
    except OSError:
        return False


def _path_of(common: Path) -> Path:
    return _views_home() / hashlib.sha256(os.fsencode(common)).hexdigest()[:32]


def _views_home() -> Path:
    return config_file().parent / VIEWS_DIR


def _common_dir(repo: indexlock.Repo) -> Path:
    """The repository's real common dir. A `.git` FILE counts only when it is a linked worktree
    the main repository itself lists: anyone who can write the file can name any git dir in it,
    but only a writer of that repository can have it point back.
    """
    dot = repo.root / ".git"
    if dot.is_symlink():
        raise RefusedError(f"{dot} is a symbolic link; the engine opens only a repository's own")
    if dot.is_dir():
        return dot
    try:
        common = _named(repo.gitdir / "commondir")
        listed = (repo.gitdir.parent == common / "worktrees"
                  and _named(repo.gitdir / "gitdir") == dot.resolve())
    except OSError:
        listed = False
    if not listed:
        raise RefusedError(f"{dot} points at {repo.gitdir}, which is no worktree of its repository")
    return common


def _named(file: Path) -> Path:
    """The path a git pointer file holds, relative to the file's own directory."""
    if not file.is_file():              # reading a pipe planted in its place would never return
        raise FileNotFoundError(file)
    text = file.read_text(encoding="utf-8", errors="replace").strip()
    return (file.parent / text).resolve()


def _refuse_links(common: Path) -> None:
    """Refuse a repository where a path git writes is a symbolic link: git would follow it out of
    the repository with the daemon's rights, onto a file the run itself cannot touch. That is
    anything directly in the common dir but `hooks`, which no engine-side git opens, and the whole
    of each directory in `_WRITTEN`: which ref a call updates is for the run to say, through HEAD
    and symbolic refs, so no single path stands for the rest.
    """
    pending = [common]
    while pending:
        held = pending.pop()
        try:
            with os.scandir(held) as entries:
                for entry in entries:
                    if entry.is_symlink() and (held != common or entry.name != "hooks"):
                        raise RefusedError(
                            f"{entry.path} is a symbolic link; git would write through it")
                    if _descends(held, entry.name, common) and entry.is_dir(follow_symlinks=False):
                        pending.append(Path(entry.path))
        except FileNotFoundError:
            if held == common:
                raise RefusedError(f"{held} does not exist") from None
        except OSError as exc:
            raise RefusedError(f"{held} cannot be read: {exc}") from exc


def _descends(held: Path, name: str, common: Path) -> bool:
    """Whether the walk enters `held/name`. The object directories named by two hex digits are
    left out: git only ever creates new files in them.
    """
    if held == common:
        return name in _WRITTEN
    return held != common / "objects" or len(name) != len("ab")


def _create(path: Path, common: Path) -> None:
    """Make the view whole and rename it into place, so a concurrent process never sees half of
    one; whichever process is second keeps the first one's.
    """
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    made = Path(tempfile.mkdtemp(dir=path.parent, prefix=_UNFINISHED))
    try:
        (made / "config").write_text(_CONFIG, encoding="utf-8")
        (made / "info").mkdir()
        for name in _LINKED:
            (made / name).symlink_to(common / name)
        made.rename(path)
    except OSError:
        shutil.rmtree(made, ignore_errors=True)
        if not path.is_dir():
            raise
