"""What a playbook's `setup:` block PROPOSES for the conversation it seeds, and what a saved one
keeps. A proposal is read and confirmed by a person, then travels the ordinary create form
through its validators; there is no apply path here.

What `proposal` returns holds three boundaries. No credential material: `connections` is
provider NAMES, never an account, since an account is an identity to act as. Nothing outside
`FIELDS`: the block is untrusted input, so a `capabilities:` or `secrets:` key reaches nothing
and is named in `unknown`. Only documents the library holds: the create route refuses others.
"""

from __future__ import annotations

import re

#: The `setup:` keys that are read; any other is dropped and named.
FIELDS = ("permissions", "rules", "workdir", "fs_write_roots", "fs_read_roots",
          "connections", "note")

#: The keys that hold slugs of library documents.
_DOC_FIELDS = ("permissions", "rules")
_ROOT_FIELDS = ("fs_write_roots", "fs_read_roots")

#: An unfilled parameter (`{{workdir}}`). Offered as a value it would be a grant to a directory
#: nobody meant.
_PLACEHOLDER = re.compile(r"\{\{[^}]*\}\}")


def _texts(value: object) -> list[str]:
    """A YAML value as a list of non-empty strings. A bare string is ONE entry, since a
    hand-edited playbook writes `permissions: shell` as readily as a list.
    """
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, (list, tuple)):
        items = [v for v in value if isinstance(v, str)]
    else:
        return []
    return [v.strip() for v in items if v.strip()]


def _providers(value: object) -> list[str]:
    """The provider NAMES a `connections:` declaration asks for. Playbooks write it as a map
    whose values would be accounts; only the keys come back.
    """
    if isinstance(value, dict):
        return sorted(k.strip() for k in value if isinstance(k, str) and k.strip())
    return sorted(set(_texts(value)))


def proposal(meta: dict, *, rules: list[str] | set[str] | None = None,
             permissions: list[str] | set[str] | None = None) -> dict:
    """The setup a playbook PROPOSES, ready to render; `rules` and `permissions` are the slugs
    the live library holds.

    Keys: those of `FIELDS`, plus `unresolved` (the `{{placeholders}}` dropped, for the person
    to fill in), `unknown` (slugs and keys that reach nothing, named so the page can say so) and
    `declares`, whether there is anything to confirm.
    """
    declared = meta.get("setup")
    raw: dict = declared if isinstance(declared, dict) else {}
    known = {"rules": set(rules or ()), "permissions": set(permissions or ())}
    out: dict = {"unresolved": [], "unknown": []}
    out["unknown"] += sorted(f"setup.{k}" for k in raw if k not in FIELDS)
    for field in _DOC_FIELDS:
        slugs = _texts(raw.get(field))
        out[field] = [s for s in slugs if s in known[field]]
        out["unknown"] += [f"{field}:{s}" for s in slugs if s not in known[field]]
    for field in _ROOT_FIELDS:
        paths = _texts(raw.get(field))
        out[field] = [p for p in paths if not _PLACEHOLDER.search(p)]
        out["unresolved"] += [p for p in paths if _PLACEHOLDER.search(p)]
    workdir = " ".join(_texts(raw.get("workdir"))[:1])
    if _PLACEHOLDER.search(workdir):
        out["unresolved"].append(workdir)
        workdir = ""
    out["workdir"] = workdir
    out["connections"] = _providers(raw.get("connections"))
    out["note"] = " ".join(str(raw.get("note") or "").split())
    out["unresolved"] = sorted(set(out["unresolved"]))
    out["declares"] = any(out[f] for f in FIELDS) or bool(out["unresolved"])
    return out


def from_config(cfg) -> dict:
    """The `setup:` block a SAVED playbook keeps: the settings its conversation ran with, empty
    ones left out. Providers stay and accounts go, because everyone who can read the library
    can read a playbook.
    """
    conns = getattr(cfg, "connections", None) or {}
    setup = {
        "permissions": sorted(getattr(cfg, "permissions", None) or []),
        "rules": sorted(getattr(cfg, "rules", None) or []),
        # no field of its own: a conversation's working directory IS its first write root
        "workdir": str(next(iter(getattr(cfg, "fs_write_roots", None) or []), "") or ""),
        # the config holds Paths, which YAML front matter cannot represent
        "fs_write_roots": sorted(str(p) for p in getattr(cfg, "fs_write_roots", None) or []),
        "fs_read_roots": sorted(str(p) for p in getattr(cfg, "fs_read_roots", None) or []),
        "connections": dict.fromkeys(sorted(conns), "") if isinstance(conns, dict) else {},
    }
    return {k: v for k, v in setup.items() if v}
