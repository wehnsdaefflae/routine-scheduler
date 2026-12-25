"""Which `static/` exports no other `static/` module imports — the scan behind the ratchet in
`test_static_imports.py`, and the `--update` that records a shrink.

An unimported export is LOW severity and the fix is dropping the `export` keyword, NEVER deleting
the symbol: it is still used inside its own module. So the debt is held SHRINK-ONLY, like the
size bar (`tests/policy/size_ratchet.json`) and the history markers (`tests/policy/prose_history.json`): the
ones that accumulated unnoticed stay named in the baseline, a NEW one reds the gate, and the set
only ever gets smaller (F985).

What counts as IMPORTED, each case pinned by a test in `test_static_imports.py`:

- a named import (`import { x } from "/static/a.js"`) imports `x`;
- a re-export (`export { x } from "/static/a.js"`) imports it too — a barrel module is how a
  no-build app shares a symbol, and a scan following only `import` would call `x` unimported
  while a live page renders it;
- a default import binds the target's `default`, which this scan never reports (nothing here
  exports a default);
- a namespace import (`import * as ns`), a bare `export * from`, a side-effect import and a
  dynamic `import()` make the TARGET OPAQUE: the importer can reach any export through the
  namespace, or names nothing at all, so no claim about that module's exports is provable and
  none is made;
- a symbol merely MENTIONED elsewhere in the served tree (a string key, a comment, markup in
  `static/index.html`) is discounted: the claim is "no importer", not "unreachable code".

Precision over recall by design — the gate exists to stop the set growing, so a symbol it cannot
prove lonely is left alone.
"""

from __future__ import annotations

import json
import posixpath
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = Path(__file__).parents[1] / "console" / "static_export_ratchet.json"
UPDATE_COMMAND = "python tests/support/static_exports.py --update"
SKIP_PARTS = frozenset({"node_modules", ".venv", "__pycache__"})

EXPORT_DECL = re.compile(r"^export\s+(?:async\s+)?(?:function|const|let|class)\s+(\w+)",
                         re.MULTILINE)
EXPORT_LIST = re.compile(r"^export\s*\{([^}]+)\}", re.MULTILINE)
FROM_CLAUSE = re.compile(r'\b(?:import|export)\s+([^;"\']*?)\s*from\s*["\']([^"\']+)["\']',
                         re.DOTALL)
SIDE_EFFECT = re.compile(r'^\s*import\s+["\']([^"\']+)["\']', re.MULTILINE)
DYNAMIC = re.compile(r'\bimport\(\s*["\']([^"\']+)["\']')


class RatchetRefusedError(Exception):
    """`--update` was asked to baseline a NEW unimported export. The set only ever shrinks."""


def exported(text: str) -> set[str]:
    """Every name a module exports — declarations and export lists, never a default."""
    names = set(EXPORT_DECL.findall(text))
    for group in EXPORT_LIST.findall(text):
        for part in group.split(","):
            if part.strip():
                names.add(part.strip().split(" as ")[-1].strip())
    return {name for name in names if name}


def clause_bindings(clause: str) -> tuple[set[str], bool]:
    """The names one import/export clause takes, and whether it makes its target opaque."""
    names = {part.strip().split()[0]
             for group in re.findall(r"\{([^}]*)\}", clause, re.DOTALL)
             for part in group.split(",") if part.strip()}
    head = re.split(r"[,{]", clause, maxsplit=1)[0].strip()
    if re.fullmatch(r"\w+", head):
        names.add("default")
    return names, bool(re.search(r"\*\s+as\s+\w+", clause)) or head == "*"


def resolve(spec: str, importer: str) -> str | None:
    """A module specifier as a path relative to `static/`, or None when it leaves the tree."""
    if spec.startswith(("http://", "https://", "//")):
        return None
    spec = spec.split("?", maxsplit=1)[0].split("#", maxsplit=1)[0]
    if spec.startswith("/static/"):
        return posixpath.normpath(spec[len("/static/"):])
    if spec.startswith("."):
        return posixpath.normpath(posixpath.join(posixpath.dirname(importer), spec))
    return None                      # a bare specifier is a package; nothing this tree owns


def _served(root: Path, suffix: str) -> dict[str, str]:
    static = root / "static"
    if not static.is_dir():
        return {}
    out = {}
    for path in sorted(static.rglob(f"*{suffix}")):
        rel = path.relative_to(static)
        if path.is_file() and not SKIP_PARTS.intersection(rel.parts):
            out[rel.as_posix()] = path.read_text(encoding="utf-8", errors="surrogateescape")
    return out


def import_graph(modules: dict[str, str]) -> tuple[dict[str, set[str]], set[str]]:
    """Per module, the names other modules import from it, and the set of opaque modules."""
    taken: dict[str, set[str]] = {}
    opaque: set[str] = set()
    for rel, text in modules.items():
        for clause, spec in FROM_CLAUSE.findall(text):
            target = resolve(spec, rel)
            if target is None or target not in modules:
                continue
            names, is_opaque = clause_bindings(clause)
            taken.setdefault(target, set()).update(names)
            if is_opaque:
                opaque.add(target)
        for spec in SIDE_EFFECT.findall(text) + DYNAMIC.findall(text):
            target = resolve(spec, rel)
            if target is not None and target in modules:
                opaque.add(target)
    return taken, opaque


def measure(root: Path = ROOT) -> dict[str, list[str]]:
    """Unimported exports, keyed by repo-relative module path, symbols sorted."""
    modules = _served(root, ".js")
    mentions = {**modules, **_served(root, ".html")}
    taken, opaque = import_graph(modules)
    found: dict[str, list[str]] = {}
    for rel, text in modules.items():
        if rel in opaque:
            continue
        lonely = []
        for name in sorted(exported(text)):
            if name in taken.get(rel, set()):
                continue
            word = re.compile(rf"\b{re.escape(name)}\b")
            if any(word.search(other) for other_rel, other in mentions.items()
                   if other_rel != rel):
                continue
            lonely.append(name)
        if lonely:
            found[f"static/{rel}"] = lonely
    return found


def load_baseline(path: Path = BASELINE_PATH) -> dict[str, list[str]]:
    # Regenerating it from the tree would baseline every export that is lonely today, so there
    # is no such command: the file is history and belongs in git.
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {str(rel): [str(n) for n in names]
            for rel, names in raw["unimported_exports"].items()}


def violations(measured: dict[str, list[str]], baseline: dict[str, list[str]]) -> list[str]:
    """One sentence per breach — the symbol, which direction it moved, and what to do."""
    found: list[str] = []
    for rel in sorted(set(measured) | set(baseline)):
        now, was = set(measured.get(rel, ())), set(baseline.get(rel, ()))
        found.extend(
            f"{rel} → {name} is a NEW unimported export: no other static/ module imports it. "
            f"Drop the `export` keyword — the symbol stays, it is still used inside its own "
            f"module — or import it where it is needed."
            for name in sorted(now - was))
        found.extend(
            f"{rel} → {name} is no longer lonely (imported now, or its `export` is gone) — "
            f"good. Record the shrink with `{UPDATE_COMMAND}`, or the entry stays as permission "
            f"to un-import it again."
            for name in sorted(was - now))
    return found


def tightened(measured: dict[str, list[str]],
              baseline: dict[str, list[str]]) -> dict[str, list[str]]:
    """The next baseline: every symbol that stopped being lonely dropped, none ever added."""
    for rel in sorted(measured):
        new = set(measured[rel]) - set(baseline.get(rel, ()))
        if new:
            raise RatchetRefusedError(
                f"{rel} → {', '.join(sorted(new))} has no entry. A new unimported export is one "
                f"to fix by dropping the `export` keyword, not to baseline.")
    return {rel: sorted(names) for rel, names in sorted(measured.items()) if names}


if __name__ == "__main__":
    if sys.argv[1:] != ["--update"]:
        sys.stderr.write(f"usage: {UPDATE_COMMAND}\n")
        raise SystemExit(2)
    try:
        entries = tightened(measure(), load_baseline())
    except RatchetRefusedError as refusal:
        sys.stderr.write(f"REFUSED: {refusal}\n")
        raise SystemExit(1) from None
    BASELINE_PATH.write_text(json.dumps({"unimported_exports": entries}, indent=2) + "\n",
                             encoding="utf-8")
    sys.stdout.write(f"{BASELINE_PATH.name}: {sum(len(v) for v in entries.values())} unimported "
                     f"export(s) in {len(entries)} module(s)\n")
