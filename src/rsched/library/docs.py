"""The library's two sets of markdown documents, one file per document:

- **rules** (`<library>/rules/`): principle prose a run applies to its own case. There is ONE
  copy; a routine holds slugs and reads the prose on demand, so a revision reaches every holder.
- **permissions** (`<library>/permissions/`): short notes on what a held permission allows. The
  `requires:` frontmatter names the capabilities the note presumes; enforcement reads the
  routine's own `capabilities:`, never this file.

Both carry a `# rule: <name> — <summary>` / `# permission: <name> — <summary>` heading.
"""

from __future__ import annotations

import re
from pathlib import Path

from rsched.core.frontmatter import parse_lenient
from rsched.core.paths import atomic_write
from rsched.permissions.capabilities import normalize_capabilities

from .assists import normalize_assists

#: The name may be a slug or a readable phrase ("ask policy"), so only the em-dash ends it: a
#: bare hyphen may belong to the slug.
_HEADING = re.compile(r"^#\s*(?:rule|permission):\s*.+?\s*—\s*(?P<summary>.+)$", re.MULTILINE)

#: What a person deciding a toggle needs to read: what the routine does with the document, what
#: it does without it, and when to hold it. `with`/`without` rather than `on`/`off`, because
#: YAML 1.1 reads a bare `on:` key as the boolean true.
EFFECT_FIELDS = ("with", "without", "when")


def doc_body(raw: str) -> str:
    """The document text without its frontmatter — what the UI shows and prompts inline."""
    return parse_lenient(raw)[1]


def _effect(raw: object) -> dict[str, str]:
    """`{with, without, when}` as strings. A missing key reads as empty, so the page shows the
    gap and the linter is what fails on it.
    """
    src = raw if isinstance(raw, dict) else {}
    return {k: str(src.get(k) or "").strip() for k in EFFECT_FIELDS}


def _title(slug: str) -> str:
    """A short human label: "run-history" → "Run history"."""
    return slug.replace("-", " ").replace("_", " ").capitalize()


def _record(path: Path) -> dict:
    """One document as the record a page lists. `requires` is empty for a rule and `assists` for
    a permission; both are normalized, with invalid entries dropped.
    """
    text = path.read_text(encoding="utf-8")
    meta, _ = parse_lenient(text)
    heading = _HEADING.search(text)
    requires, _ = normalize_capabilities(meta.get("requires"), label="requires", requires=True)
    assists, _ = normalize_assists(meta.get("assists"), rule=path.stem)
    return {"slug": path.stem,
            "summary": heading.group("summary").strip() if heading else "",
            "effect": _effect(meta.get("effect")),
            "title": _title(path.stem),
            "tags": meta.get("tags") or [],
            "requires": requires,
            "assists": [{"id": a.id, "moment": a.moment, "payload": a.payload,
                         "predicate": a.predicate, "line": a.line,
                         **({"perform": a.perform} if a.perform else {})} for a in assists]}


def _paths(home: Path) -> list[Path]:
    return sorted(home.glob("*.md")) if home.is_dir() else []


def list_docs(home: Path) -> list[dict]:
    """Every document in `home` as a record, in file order."""
    return [_record(path) for path in _paths(home)]


def slugs(home: Path) -> list[str]:
    """The slugs `list_docs` lists, in its order, without parsing a file."""
    return [path.stem for path in _paths(home)]


def read_doc(home: Path, slug: str) -> str | None:
    """The document's whole text, or None when the library has no such document."""
    p = home / f"{slug}.md"
    return p.read_text(encoding="utf-8") if p.is_file() else None


def write_doc(home: Path, slug: str, content: str) -> None:
    """Replace the document atomically. The caller lints before and commits after."""
    atomic_write(home / f"{slug}.md", content)
