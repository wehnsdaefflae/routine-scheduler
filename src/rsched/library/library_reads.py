"""The library's parsed documents, read once per CHANGE instead of once per request.

Every permission doc, rule doc and util header is a file a git commit rewrites, and the
whole-library lint is an AST pass over the same tree — so the package's stat-fingerprint
memo is the whole of what this module adds, and the functions below are the ONE way the
web layer reaches those parsers.

What it costs to read them per request was measured on the live instance (2026-09-22
slow-request ring): `GET /api/library` re-linted every workflow, rule, permission, reminder
and playbook and re-parsed 110 util headers on every call, 3.7-4.3 s; a sibling endpoint
parsed the permission library a dozen times over at the same cost. Both were fetched when
any routine page opened, where a dozen CPU-bound handlers then serialize under the GIL and
a one-file read beside them takes 3.2 s. CLAUDE.md's 2026-09-12 rule removed them from the
bus-event refetch path; this makes the parses cheap wherever they are still called.

Results are `memoized_shared` — the record lists are large and a deep copy per request
would cost what the memo saves — so every caller treats what it gets back as IMMUTABLE
and builds new dicts rather than editing these.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core import memo


def docs(home: Path) -> list[dict]:
    """`library_docs.list_docs(home)` — every conduct/rule doc in a docs home as a record
    (summary, effect, title, requires, assists), reparsed only when the directory changes.
    """
    from .library_docs import list_docs

    return memo.memoized_shared(f"library-docs:{home}", memo.tree_paths(home, "*.md"),
                                lambda: list_docs(home))


def doc_slugs(home: Path) -> list[str]:
    """The slugs alone — `library_docs.slugs`, off the same memo."""
    return [d["slug"] for d in docs(home)]


def requires(permissions_home: Path) -> dict[str, dict]:
    """`declarations.read_library_requires` — slug → the capabilities each permission doc's
    instructions presume, the docs↔capabilities dependency map the floor reads.
    """
    from rsched.permissions.declarations import read_library_requires

    return memo.memoized_shared(f"library-requires:{permissions_home}",
                                memo.tree_paths(permissions_home, "*.md"),
                                lambda: read_library_requires(permissions_home))


def expects(docs_home: Path) -> dict[str, dict]:
    """`declarations.read_library_expects` — slug → the entities each doc's prose presumes (the
    SOFT edge), for permissions/ and rules/ alike. The setup surface joins it on every read,
    and an authoring approval's blast radius joins every holder's surface twice.
    """
    from rsched.permissions.declarations import read_library_expects

    return memo.memoized_shared(f"library-expects:{docs_home}",
                                memo.tree_paths(docs_home, "*.md"),
                                lambda: read_library_expects(docs_home))


def assists(rules_home: Path):
    """`assists.read_library_assists` — every assist every library rule declares."""
    from .assists import read_library_assists

    return memo.memoized_shared(f"library-assists:{rules_home}",
                                memo.tree_paths(rules_home, "*.md"),
                                lambda: read_library_assists(rules_home))


def utils(libraries_home: Path) -> list[dict]:
    """`utils_lib.list_utils` — every global util's parsed header (110 of them live)."""
    from rsched.utils.utils_lib import list_utils

    return memo.memoized_shared(f"library-utils:{libraries_home}",
                                memo.tree_paths(libraries_home / "utils", "*/main.py"),
                                lambda: list_utils(libraries_home))


def lint(libraries_home: Path) -> dict[str, list[str]]:
    """`workflows.lint.lint_all` — path-relative-name → problems for the whole library."""
    from rsched.lint.lint import lint_all

    return memo.memoized_shared(f"library-lint:{libraries_home}",
                                _lint_sources(libraries_home),
                                lambda: lint_all(libraries_home))


def _lint_sources(home: Path) -> list[Path]:
    """Every file `lint_all` reads — the six kinds it walks, each with its own dir, so a
    doc added to any of them invalidates the verdict for all of them. A kind `lint_all`
    learns to walk joins this list the same day: settings patterns were linted for a release
    while a pattern pulled or added left the Library page on the verdict from before it.
    """
    from rsched.reminders import curated

    from .patterns import store as patterns
    from .playbooks import playbooks
    from .workflows import library

    return [*memo.tree_paths(library.workflows_dir(home), "*.py"),
            *memo.tree_paths(library.rules_dir(home), "*.md"),
            *memo.tree_paths(library.permissions_dir(home), "*.md"),
            *memo.tree_paths(curated.reminders_home(home), "*.json"),
            *memo.tree_paths(playbooks.playbooks_dir(home), "*/MAIN.md"),
            *memo.tree_paths(patterns.home(home), "*.yaml")]
