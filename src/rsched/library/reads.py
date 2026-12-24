"""The library's parsed documents, read once per CHANGE instead of once per request.

Parsing every document per request serializes the console's page loads under the GIL, so the
web layer, the setup surface and the read models reach the parsers through these. Results are
shared, not copied: every caller treats what it gets back as IMMUTABLE.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core import memo
from rsched.utils import catalog

from . import docs as library_docs
from .assists import Assist, read_library_assists


def docs(home: Path) -> list[dict]:
    """`docs.list_docs`: every rule or permission document in `home`, as records."""
    return memo.memoized_shared(f"library-docs:{home}", memo.tree_paths(home, "*.md"),
                                lambda: library_docs.list_docs(home))


def doc_slugs(home: Path) -> list[str]:
    """The slugs alone, off the same memo."""
    return [d["slug"] for d in docs(home)]


def assists(rules_home: Path) -> list[Assist]:
    """`assists.read_library_assists`: every assist every library rule declares."""
    return memo.memoized_shared(f"library-assists:{rules_home}",
                                memo.tree_paths(rules_home, "*.md"),
                                lambda: read_library_assists(rules_home))


def utils(libraries_home: Path) -> list[dict]:
    """`catalog.list_utils`: every global util's parsed header."""
    return memo.memoized_shared(f"library-utils:{libraries_home}",
                                memo.tree_paths(libraries_home / "utils", "*/main.py"),
                                lambda: catalog.list_utils(libraries_home))
