"""A policy's granted roots as they are at the moment of a call: a dead mount among them, a missing
one, a link planted since the grant was checked.

Every touch of a root asks `_unreadable` first, so one hung mount cannot raise out of a later step.
"""

from __future__ import annotations

import contextlib
import logging
import os
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.core.paths import expand, within
from rsched.permissions import fsroots

from . import owncode, rootseal
from .refusal import SandboxRefusal

if TYPE_CHECKING:
    from .sandbox import SandboxPolicy

#: The jail's one log channel: what is dropped here is dropped from the jail `sandbox` composes.
log = logging.getLogger("rsched.sandbox.sandbox")

_warned: set[str] = set()


def warn_once(key: str, message: str) -> None:
    if key not in _warned:
        _warned.add(key)
        log.warning("%s", message)


def _unreadable(root: Path | str) -> bool:
    """True when the kernel cannot stat this granted root at all — a half-dead mount. THE ONE
    probe every root touch in `wrap` asks. A path that merely does not exist is not unreadable:
    a missing write root is created and a missing read root warned about.
    """
    try:
        Path(root).stat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def unreadable_roots(policy: SandboxPolicy) -> tuple[str, ...]:
    """The granted roots of `policy` the kernel cannot stat, read and write alike — for the
    observation the RUN reads, which `wrap`'s log line never reaches.
    """
    return tuple(str(root) for root in (*policy.read_roots, *policy.write_roots)
                 if _unreadable(root))


def drop_unreadable(policy: SandboxPolicy) -> SandboxPolicy:
    """The policy without the READ roots the kernel cannot stat, each one named in the log.
    Degrade, do not abort: a util that needed the dead root then fails on its own merits,
    instead of every util in the run failing on a root it never opens.
    """
    kept, dropped = [], []
    for root in policy.read_roots:
        if _unreadable(root):
            dropped.append(root)
            warn_once(f"eio:{root}", f"granted read root {root} cannot be read "
                                      f"(the kernel cannot stat it — a dead or flaky mount): "
                                      f"dropped from the util jail for this call, so the rest "
                                      f"of the run's tools keep working")
            continue
        kept.append(root)
    if not dropped:
        return policy
    return replace(policy, read_roots=tuple(kept))


def refuse_unreadable(policy: SandboxPolicy) -> None:
    """Raise `SandboxRefusal` naming any WRITE root the kernel cannot stat. Asymmetric with the
    read side on purpose: a dropped read is a loss the run can discover, a dropped write lands
    nowhere it was meant to.
    """
    dead = [str(root) for root in policy.write_roots if _unreadable(root)]
    if dead:
        raise SandboxRefusal(
            f"granted write root(s) {', '.join(dead)} cannot be read (the kernel cannot stat "
            f"them — a dead or flaky mount), so the jail cannot grant the write they exist for. "
            f"A write root is not degraded the way a read root is: a write under it would land "
            f"nowhere it was meant to. Remove the root from this routine's fs_write_roots, or "
            f"repair the mount.")


def ensure_write_roots(policy: SandboxPolicy) -> None:
    """Create the granted write roots that do not exist yet. The child wrapper skips a path it
    cannot open, so a missing root would be dropped silently and the grant surface as a
    permission error on first use: the grant implies the directory. Read roots are NOT created
    (that would mask a config typo) — a missing one is warned about, once per path. The jails' uv
    cache is made here too: a jail that sees `~/.cache` entry by entry cannot add it.
    """
    with contextlib.suppress(OSError):     # uv names the folder it cannot use
        owncode.jail_uv_dir(Path.home()).mkdir(parents=True, exist_ok=True)
    for root in [*policy.write_roots, *([policy.own_dir] if policy.own_dir else [])]:
        try:
            Path(root).mkdir(parents=True, exist_ok=True)
        except OSError as exc:   # e.g. the root is actually a file, or a parent is read-only
            warn_once(f"wr:{root}", f"cannot create granted write root {root}: {exc}")
    for root in policy.read_roots:
        if not Path(root).exists():
            warn_once(f"ro:{root}", f"granted read root {root} does not exist — "
                                     f"it grants nothing until created")


def without_planted_links(policy: SandboxPolicy) -> SandboxPolicy:
    """The policy without the granted roots that reach a credential store only THROUGH A
    SYMLINK. A grant is checked as the root is when granted; the jail opens it as it is NOW, and
    Landlock follows a link planted since. A root naming a store OPENLY is kept: the config
    loader reports it and keeps it on purpose.
    """
    def keep(roots: tuple[Path, ...]) -> tuple[Path, ...]:
        kept = []
        for root in roots:
            if fsroots.reaches_store_only_through_a_link(root):
                warn_once(f"guarded:{root}", f"dropped granted root {root} from the util "
                                              "jail: it is a symlink into a credential store "
                                              "— the config dir, ~/.credentials or ~/.ssh")
                continue
            kept.append(root)
        return tuple(kept)

    return replace(policy, read_roots=keep(policy.read_roots),
                   write_roots=keep(policy.write_roots))


def admit(declared: str, granted: tuple[Path, ...]) -> Path | None:
    """A declared private path, resolved, when a granted root equals or contains it; else None.

    `$VAR` expands from the DAEMON's environment, never the run's — a run that could set the
    variable could aim the mount. Containment is judged on the RESOLVED path, as Landlock
    mounts it: `<granted>/../secret` and a symlink out of the root are lexically under the
    grant and open a path that is not.
    """
    expanded = os.path.expandvars(declared)
    if "$" in expanded:
        return None          # the variable is not set daemon-side: it names no path at all
    resolved = expand(expanded).resolve()
    for root in granted:
        if within(root, resolved):
            return resolved
    return None


def real_roots(roots: tuple[Path, ...]) -> dict[str, str]:
    """Each root with the path it really is, resolved here and nowhere later; one that has become a
    link into a credential store since it was checked is dropped.
    """
    return {str(root): real for root, real in zip(roots, rootseal.resolved(roots), strict=True)
            if fsroots.touches_store(expand(root)) or not fsroots.touches_store(Path(real))}
