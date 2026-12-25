"""Which files of a run the console may serve: one resolution, used by the files card to offer a
click and by the route behind it, so a click is offered exactly where it is honoured.

What the routine may read, the operator may open: the run dir, the routine dir and the routine's
granted read roots. Write roots do not count. The grants come from the live `routine.yaml` on
every call, never from a record, so revoking one stops the serving at once.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core import paths
from rsched.runs import registry
from rsched.sandbox.sandbox import shared_read_roots


def granted_roots(server: ServerConfig, routine_dir: Path) -> list[Path]:
    """The routine's effective read roots as configured: its `fs_read_roots` plus the
    instance-wide shared read-only assets, unresolved, because resolving one on a network share
    is slow. A routine whose config will not parse grants nothing.

    A run's one-time grants are absent: they live in the run's memory and end with it.
    """
    try:
        cfg, _problems = registry.load_config(routine_dir)
        granted = [*(cfg.fs_read_roots if cfg is not None else ()), *shared_read_roots(server)]
    except Exception:                        # a config we cannot read grants nothing
        return []
    return [Path(root) for root in granted]


def roots_for_run(server: ServerConfig, run_dir: Path, routine_dir: Path, *,
                  skip: Callable[[Path], bool] | None = None) -> tuple[Path, ...]:
    """Every tree this run's files may be served from: the routine dir, the run dir, then each
    granted root that is a directory, resolved.

    `skip` leaves out the granted roots it is true for without resolving them. The files card
    passes "on a network share": a local file's resolved path can never lie inside one.
    """
    roots = [routine_dir, run_dir]
    for root in granted_roots(server, routine_dir):
        if skip is not None and skip(root):
            continue
        try:
            resolved = root.resolve()
        except OSError:
            continue
        if resolved.is_dir() and resolved not in roots:
            roots.append(resolved)
    return tuple(roots)


def candidates(path: str, run_dir: Path, roots: Sequence[Path],
               bases: Sequence[str] = ()) -> Iterator[Path]:
    """Every resolved path inside `roots` that a card row's `path` may name, likeliest first.

    A relative path is tried under the dirs of the runs that touched it (`bases`, relative to
    `run_dir`: a child's working dir is `sub/<n>`), then under each root. Nothing says the file
    exists, and serving one still has to prove its containment as opened (`containment`).
    """
    if not path:
        return
    rel = Path(path)
    tried = ([rel] if rel.is_absolute()
             else [run_dir / b / rel for b in bases if b] + [root / rel for root in roots])
    for cand in tried:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        # `within` is reached through its module on every call: the symlink-race tests wrap it
        # there, and a name bound at import would escape the wrapper.
        if any(paths.within(root, resolved) for root in roots):
            yield resolved


def servable_rel(path: str, run_dir: Path, roots: Sequence[Path],
                 bases: Sequence[str] = ()) -> bool:
    """Whether the file route would open what a card row names. A file that is gone is not
    servable either: the click would 404.
    """
    return any(cand.is_file() for cand in candidates(path, run_dir, roots, bases))
