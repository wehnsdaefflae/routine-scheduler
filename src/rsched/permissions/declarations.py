"""What a LIBRARY doc declares about access: `requires:`, the hard edge, and `expects:`, the
soft one — read from frontmatter into normalized maps by slug.

`requires:` (permission docs only) names the capabilities the cascade switches on and the
floor keeps on. `expects:` (permission and rule docs alike) names entities the prose presumes —
a bound machine, an exposed secret, a write root — and the engine never forces: it grants
nothing and blocks nothing. Nothing under a routine dir is ever consulted, and a doc that
cannot be read or parsed declares nothing.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core import memo
from rsched.core.frontmatter import parse_lenient

from .capabilities import normalize_capabilities
from .entities import CLASSES, parse_entity


def normalize_expects(raw: object) -> tuple[dict, list[str]]:
    """Validate and normalize an `expects:` mapping of entity CLASS → names, where "*" means
    at least one of that class. Returns (mapping, problems); an invalid row is dropped and
    reported, never raised — a soft edge must not be able to break a run.
    """
    if raw is None:
        return {}, []
    if not isinstance(raw, dict):
        return {}, [(f"expects must be a mapping of entity class → names "
                     f"({' / '.join(CLASSES)}; '*' means at least one)")]
    out: dict[str, list[str]] = {}
    problems: list[str] = []
    for cls, vals in raw.items():
        if cls not in CLASSES:
            problems.append(f"expects.{cls}: unknown entity class "
                            f"(expected {' / '.join(CLASSES)})")
            continue
        items = vals if isinstance(vals, list) else [vals]
        keep: list[str] = []
        for item in items:
            if not isinstance(item, str) or not item.strip():
                problems.append(f"expects.{cls}: entries must be non-empty strings")
                continue
            name = item.strip()
            if name != "*":
                parsed = parse_entity(f"{cls}:{name}")
                if parsed is None:
                    problems.append(f"expects.{cls}: {name!r} is not a valid {cls} entity "
                                    "name (or use '*' for 'at least one')")
                    continue
                # the canonical spelling: an fs root is compared with a routine's own roots,
                # which are stored expanded, while a library doc can only name a home as `~`
                name = parsed[1]
            if name not in keep:
                keep.append(name)
        if keep:
            out[cls] = keep
    return out, problems


def _frontmatter(path: Path) -> dict:
    """One doc's frontmatter, leniently: a bad edit never takes policy loading down."""
    try:
        return parse_lenient(path.read_text(encoding="utf-8"))[0]
    except OSError:
        return {}


def read_library_requires(permissions_home: Path) -> dict[str, dict]:
    """Slug → normalized `requires:` for every library permission doc that declares one — the
    vocabulary of reservable capabilities and the docs↔capabilities dependency map.
    """
    out: dict[str, dict] = {}
    if not permissions_home.is_dir():
        return out
    for path in sorted(permissions_home.glob("*.md")):
        req, _ = normalize_capabilities(_frontmatter(path).get("requires"), label="requires",
                                        requires=True)
        if req:
            out[path.stem] = req
    return out


def read_library_expects(docs_home: Path) -> dict[str, dict]:
    """Slug → normalized `expects:` for every doc in `docs_home` that declares one."""
    out: dict[str, dict] = {}
    if not docs_home.is_dir():
        return out
    for path in sorted(docs_home.glob("*.md")):
        exp, _ = normalize_expects(_frontmatter(path).get("expects"))
        if exp:
            out[path.stem] = exp
    return out


def library_requires(permissions_home: Path) -> dict[str, dict]:
    """`read_library_requires`, read once per change. Shared between callers, which treat it as
    IMMUTABLE.
    """
    return memo.memoized_shared(f"library-requires:{permissions_home}",
                                memo.tree_paths(permissions_home, "*.md"),
                                lambda: read_library_requires(permissions_home))


def library_expects(docs_home: Path) -> dict[str, dict]:
    """`read_library_expects`, read once per change. Shared between callers, which treat it as
    IMMUTABLE.
    """
    return memo.memoized_shared(f"library-expects:{docs_home}",
                                memo.tree_paths(docs_home, "*.md"),
                                lambda: read_library_expects(docs_home))
