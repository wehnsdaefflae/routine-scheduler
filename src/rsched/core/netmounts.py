"""Which paths live on a NETWORK filesystem — decided from the mount table, never by a stat.

On a network share every path component is a round trip, so a caller that must know which
paths are behind one BEFORE touching them can only ask lexically: the path lies under a mount
point whose filesystem type is a network or FUSE one. `autofs` counts — it is what an
automounted share lists while unmounted, and the next access pays the connect; `fuseblk` does
not, being a local block device. A local SYMLINK into a share is not caught: telling it apart
needs the resolution this avoids, so it is checked as local — correct, only slower.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

#: Filesystem types whose metadata calls cross a network, beside every `fuse.*` one.
_NETWORK_TYPES = frozenset({"nfs", "nfs4", "cifs", "smb3", "smbfs", "9p", "ceph", "autofs"})

MOUNTS = Path("/proc/self/mounts")


def _is_network(fstype: str) -> bool:
    return fstype in _NETWORK_TYPES or (fstype.startswith("fuse.") and fstype != "fuseblk")


def network_mounts(mounts: Path = MOUNTS) -> tuple[Path, ...]:
    """Every mount point whose filesystem is a network or FUSE one, deepest first. A table
    that cannot be read yields none, so every path is checked as local — slower, never wrong.
    """
    try:
        lines = mounts.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ()
    points = set()
    for line in lines:
        fields = line.split()
        if len(fields) >= 3 and _is_network(fields[2]):
            # procfs escapes a space in a mount point as \040
            points.add(Path(fields[1].replace("\\040", " ")))
    return tuple(sorted(points, key=lambda p: len(p.parts), reverse=True))


def on_network(path: Path, mounts: Sequence[Path]) -> bool:
    """Whether `path` lies at or under one of `mounts` — lexically, with no filesystem call."""
    return any(path == m or m in path.parents for m in mounts)
