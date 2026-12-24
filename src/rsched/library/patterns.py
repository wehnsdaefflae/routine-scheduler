"""The settings-pattern FILES: `<library>/patterns/<slug>.yaml`, one immutable document each.

A pattern is created, read and deleted, never edited: an edit in place would change what every
follower follows without any of them changing. Deleting one leaves its followers' settings
alone, since those are the routine's own. What a document may say, and the pattern it is read
as, is `settings/patterns.py`; this module knows only the files and who names them.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from rsched.core.ids import slugify
from rsched.core.paths import read_yaml

SUBDIR = "patterns"
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,60}$")


def home(libraries_home: Path) -> Path:
    return Path(libraries_home) / SUBDIR


def path(libraries_home: Path, slug: str) -> Path:
    """The file a pattern slug names. Raises ValueError for text that is not a slug, which is
    what keeps a caller's text inside the directory.
    """
    if not _SLUG.fullmatch(slug or ""):
        raise ValueError(f"{slug!r} is not a pattern slug (kebab-case)")
    return home(libraries_home) / f"{slug}.yaml"


def _parse(file: Path) -> tuple[dict | None, str]:
    """The file's mapping, or `(None, why)`. A file broken by hand or by a merge is a finding to
    report, never an exception for every page that lists patterns.
    """
    try:
        doc = read_yaml(file, {})
    except (OSError, yaml.YAMLError) as exc:
        return None, f"invalid YAML: {exc}"
    return (doc, "") if isinstance(doc, dict) else (None, "a pattern is a mapping")


def _files(libraries_home: Path) -> list[Path]:
    d = home(libraries_home)
    return sorted(d.glob("*.yaml")) if d.is_dir() else []


def document(libraries_home: Path, slug: str) -> dict | None:
    """The pattern's document as written, or None when there is none to use: no such file, or a
    file that holds no mapping (`unusable` names those).
    """
    try:
        file = path(libraries_home, slug)
    except ValueError:
        return None
    return _parse(file)[0] if file.is_file() else None


def documents(libraries_home: Path) -> dict[str, dict]:
    """Every pattern `document` can read, by slug and in file order, each file parsed once."""
    found = ((f.stem, document(libraries_home, f.stem)) for f in _files(libraries_home))
    return {slug: doc for slug, doc in found if doc is not None}


def unusable(libraries_home: Path) -> dict[str, str]:
    """File name → why, for each file `documents` leaves out — so `rsched lint` names it, since
    every other reader passes it over.
    """
    out: dict[str, str] = {}
    for f in _files(libraries_home):
        if not _SLUG.fullmatch(f.stem):
            out[f.name] = "the file name is not a pattern slug (kebab-case)"
        elif why := _parse(f)[1]:
            out[f.name] = why
    return out


def exists(libraries_home: Path, slug: str) -> bool:
    """Whether there is a FILE by that slug, usable or not: a broken one is still the operator's
    to delete.
    """
    try:
        return path(libraries_home, slug).is_file()
    except ValueError:
        return False


def delete(libraries_home: Path, slug: str) -> bool:
    """Remove the file; False when there is none. The caller drops the followers' references
    and commits.
    """
    file = path(libraries_home, slug)
    if not file.is_file():
        return False
    file.unlink()
    return True


def followers(routines_home: Path, slug: str) -> list[str]:
    """Routines whose `routine.yaml` names this pattern, read from the files because the
    reference lives nowhere else. A file that does not parse names nothing; its own loader
    reports it.
    """
    out = []
    for cfg in sorted(Path(routines_home).glob("*/routine.yaml")):
        try:
            raw = read_yaml(cfg, {})
        except (OSError, yaml.YAMLError):
            continue
        if isinstance(raw, dict) and raw.get("pattern") == slug:
            out.append(cfg.parent.name)
    return out


def unique_slug(libraries_home: Path, title: str) -> str:
    """A free slug for a new pattern titled `title`."""
    base = slugify(title, default="pattern")[:50].strip("-") or "pattern"
    slug, n = base, 2
    while (home(libraries_home) / f"{slug}.yaml").exists():
        slug, n = f"{base}-{n}", n + 1
    return slug
