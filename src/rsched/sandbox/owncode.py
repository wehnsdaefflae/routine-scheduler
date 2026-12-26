"""The files the UNJAILED scheduler executes, and how a jail's writable folders leave them out:
its interpreter, its environment, its source, and the uv caches it was installed from — uv
hard-links an installed package to its cache, and installs the next one from there.

Landlock has no deny rule, so a writable folder holding one of them is opened entry by entry
(`writable`). Jailed commands build their environments in a cache of their own (`jail_uv_dir`).
"""

from __future__ import annotations

import os
import sys
import sysconfig
from pathlib import Path

from rsched.core.paths import within


def jail_uv_dir(home: Path) -> Path:
    """The uv cache of every jailed command, its managed Pythons included. No scheduler process
    outside the jail reads it.
    """
    return home / ".cache" / "rsched-uv"


def venv_is_ours() -> bool:
    """May this user write the scheduler's packages? Then uv installed them from this user's cache,
    as on a host install. The image's belong to another user, whose cache no jail sees.
    """
    return os.access(sysconfig.get_path("purelib"), os.W_OK)


def files() -> list[Path]:
    """The folders the scheduler executes from, as they really are; one may not exist yet."""
    paths: list[str | Path] = [sys.prefix, sys.base_prefix, Path(__file__).parents[1]]
    if venv_is_ours():
        paths.append(Path.home() / ".cache" / "uv")
        if cache := os.environ.get("UV_CACHE_DIR"):
            paths.append(cache)
        if caches := os.environ.get("XDG_CACHE_HOME"):
            paths.append(Path(caches) / "uv")
    return [Path(os.path.realpath(p)) for p in paths]


def writable(root: Path) -> list[str]:
    """What of the folder `root` a jail may write: `root` itself, or, when one of `files` lies in
    it, its entries without the one holding that. A symlink is left out: a rule would follow it.
    """
    real = Path(os.path.realpath(root))
    inside = [p.relative_to(real).parts for p in files() if within(real, p)]
    if not inside:
        return [str(root)]
    if () in inside:
        return []
    closed = {parts[0] for parts in inside}
    try:
        with os.scandir(real) as entries:
            return sorted(e.path for e in entries if e.name not in closed and not e.is_symlink())
    except OSError:
        return []


def exposed(writable_roots: list[str]) -> list[str]:
    """Those of `files` that lie in one of a jail's `writable_roots`."""
    roots = [Path(os.path.realpath(r)) for r in writable_roots]
    return sorted({str(p) for p in files() if any(within(r, p) for r in roots)})


def shared_packages() -> list[str]:
    """The installed package files that have a second name somewhere (a hard link), by which a jail
    could reach them wherever that name lies.
    """
    found = []
    for site in {sysconfig.get_path("purelib"), sysconfig.get_path("platlib")}:
        for folder, _dirs, names in os.walk(site):
            for name in names:
                path = os.path.join(folder, name)  # noqa: PTH118 — thousands of files, plain strings
                try:
                    linked = os.lstat(path).st_nlink > 1
                except OSError:
                    continue
                if linked:
                    found.append(path)
    return sorted(found)
