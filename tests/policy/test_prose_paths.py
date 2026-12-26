"""A path a source file's prose points at must exist: a docstring under `src/`, and any
backticked path in a console module."""

from __future__ import annotations

import ast
import re

import pytest

from tree_index import ROOT, SRC, Parsed, over, static_texts

#: The rootings this tree's prose uses for a relative path — repo root, the package, the
#: package's own namespace (`engine/actions/validate.py`), `static` (`views/run/page.js`) and `tests`.
ROOTS = ("", "src/rsched/", "src/", "static/", "tests/")

#: A backticked path carrying a directory, in one of the namespaces this repo owns. Anchoring on
#: the leading segment is what keeps a foreign path (`/etc/hosts`, a URL fragment) out.
PATH_RE = re.compile(
    r"`((?:src|static|tests|deploy|docs|config|engine|web|daemon|hooks|readmodels|endpoints"
    r"|views|components|cli|gatekit)/[\w./-]+\.(?:py|js|css|md|html|json|jsonl|toml|yaml|yml))`"
)

def _resolves(rel: str) -> bool:
    return any((ROOT / (root + rel)).exists() for root in ROOTS)


def _citations(text: str) -> list[str]:
    return [m.group(1) for m in PATH_RE.finditer(text)]


@over(SRC)
def _docstring_citations(file: Parsed) -> list[str]:
    documented = ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
    return [cited for node in file.nodes if isinstance(node, documented)
            for cited in _citations(ast.get_docstring(node) or "")]


def _source_citations() -> dict[str, list[str]]:
    return {path.relative_to(ROOT).as_posix(): c for path, c in _docstring_citations().items()}


def _console_citations() -> dict[str, list[str]]:
    return {f"static/{rel}": _citations(text) for rel, text in static_texts(".js").items()}


@pytest.mark.parametrize(("citations", "floor"), [(_source_citations, 40),
                                                  (_console_citations, 0)],
                         ids=["source", "console"])
def test_every_path_prose_names_exists(citations, floor) -> None:
    """The floor is on how many are READ: only a dead pattern finds next to none."""
    named = [(where, cited) for where, found in citations().items() for cited in found]
    assert len(named) > floor, "the pattern has stopped matching this tree's prose"
    assert [f"{where} names `{cited}`" for where, cited in named if not _resolves(cited)] == []


def test_a_citation_is_a_backticked_path_with_a_directory_and_resolves_under_a_rooting() -> None:
    assert _citations("it renders (`static/components/notices.js`).") == [
        "static/components/notices.js"]
    assert _citations("see skew for the comparison; `foo.py`; /etc/hosts") == []
    assert not _resolves("static/components/notices.js")
    assert _resolves("static/components/chrome/skew-banner.js")
    assert _resolves("components/chrome/skew-banner.js"), "the `static/` rooting"
