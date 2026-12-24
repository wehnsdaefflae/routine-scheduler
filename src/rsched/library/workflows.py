"""The library's workflow PATTERNS: one `<slug>.py` file each, listed and read live — there is no
index. What a pattern file holds is `pyworkflow.py`'s.
"""

from __future__ import annotations

from pathlib import Path

from .pyworkflow import parse_py
from .repo import workflows_dir


def list_workflows(home: Path) -> list[dict]:
    """The catalog, by slug. A pattern that does not parse is listed under its file name alone,
    so a broken one is seen rather than missing.
    """
    out = []
    for path in sorted(workflows_dir(home).glob("*.py")):
        try:
            meta = parse_py(path.read_text(encoding="utf-8"))
        except (SyntaxError, ValueError):
            meta = {}
        out.append({"slug": path.stem, "file": path.name,
                    "name": meta.get("name", path.stem),
                    "description": meta.get("description", ""),
                    "when_to_use": str(meta.get("when_to_use", "")).strip(),
                    "version": meta.get("version", 0),
                    "includes": meta.get("includes") or [],
                    "tags": meta.get("tags") or []})
    return out


def read_workflow(home: Path, slug: str) -> tuple[dict, str]:
    """(meta, source) of `<slug>.py`; the whole file is the pattern. Raises FileNotFoundError, or
    what `parse_py` raises.
    """
    raw = (workflows_dir(home) / f"{slug}.py").read_text(encoding="utf-8")
    return parse_py(raw), raw


def unusable_reason(slug: str, exc: Exception) -> str:
    """Why `read_workflow(slug)` raised, in words for a person: MISSING, which the next boot's
    seed sync repairs, or present and unparseable, which only an edit does.
    """
    if isinstance(exc, FileNotFoundError):
        return f"the library has no '{slug}' workflow — restart the daemon to seed it ({exc})"
    where = f" at line {exc.lineno}" if isinstance(exc, SyntaxError) and exc.lineno else ""
    return (f"the library's '{slug}' workflow does not parse{where}: {exc}. Everything "
            f"materialized from it fails until workflows/{slug}.py is repaired in the Library "
            f"tab — `rsched lint --kind workflows` lists every broken pattern.")
