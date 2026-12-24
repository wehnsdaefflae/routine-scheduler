"""What a util's whole CALL TREE declares — the root plus every sibling reached through
`calls:`. One call tree runs inside one jail and one environment, so a caller inherits what
its callees declared; and a `calls:` edge hands the callee's credentials and jail to the
caller, so whoever gates a call reads the tree, not the root. Undeclared is not granted: an
unknown `net:` line or a missing `fs:` line contributes nothing.
"""

from __future__ import annotations

from pathlib import Path
from typing import NamedTuple

from . import library
from .header import parse_header


class UtilNeeds(NamedTuple):
    """What one util's call tree declares it needs — the inputs its jail and env are built
    from — and `tree`, the utils that declared them (the root and every callee, sorted).
    """

    secrets: set[str]
    net: bool
    optional: set[str]
    fs_roots: bool
    fs_paths: tuple[tuple[str, str], ...]
    tree: tuple[str, ...] = ()


def util_needs(home: Path, name: str) -> UtilNeeds:
    """What util `name` declares, resolved transitively over its `calls:` siblings; a util the
    library does not hold contributes nothing but its name.

    OPTIONALITY IS THE ROOT'S CALL. A callee's required secret is required when the callee
    runs, and only the util being called knows whether its path to that callee is taken. So a
    `?` on the ROOT's own `secrets:` line wins over a callee's required declaration, while
    among callees one required declaration makes the secret required.

    The fs half only names what the jail MAY mount; whether it does is decided against the
    grants the run holds.
    """
    secrets: set[str] = set()
    required: set[str] = set()
    root_optional: set[str] = set()
    net = False
    fs_roots = False
    fs_paths: list[tuple[str, str]] = []
    seen: set[str] = set()
    stack = [name]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        src = library.read_util(home, current)
        if src is None:
            continue
        header = parse_header(src)
        opt = {s.upper() for s in header["optional_secrets"]}
        declared = {s.upper() for s in header["secrets"]}
        if current == name:
            root_optional |= opt
        secrets.update(declared)
        required.update(declared - opt)
        net = net or header["net"] == "outbound"
        fs_roots = fs_roots or header["fs_roots"]
        fs_paths += [p for p in header["fs_paths"] if p not in fs_paths]
        stack += header["calls"]
    return UtilNeeds(secrets, net, secrets - (required - root_optional), fs_roots,
                     tuple(fs_paths), tuple(sorted(seen)))
