"""ONE read of the source trees for every check that scans them. A check registers what it wants
from each Python file with `over(<root>)`; the first one asked for its answers parses that root
once and runs every registered check over it, so ten scanners cost one parse.

Nothing holds a parsed tree afterwards: the suite's own files are several hundred MB of `ast`, and
the process that scans them goes on to run other tests. Standard library only, because the
ratchets' `--update` commands import it outside any venv.
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from functools import cache, cached_property
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "rsched"
STATIC = ROOT / "static"
TESTS = ROOT / "tests"


class Parsed:
    """One Python file as a check sees it: where it is, its text, its tree and the tree's nodes."""

    def __init__(self, path: Path):
        self.path = path
        self.rel = path.relative_to(ROOT).as_posix()
        self.text = path.read_text(encoding="utf-8")
        self.tree = ast.parse(self.text, filename=str(path))

    @cached_property
    def nodes(self) -> tuple[ast.AST, ...]:
        """Every node, in `ast.walk` order — walked once however many checks read it."""
        return tuple(ast.walk(self.tree))


class Scan[T]:
    """A registered check. Calling it gives its answer per file, in path order."""

    def __init__(self, root: Path, read: Callable[[Parsed], T]):
        self.root, self.read = root, read
        self.answers: dict[Path, T] | None = None

    def __call__(self) -> dict[Path, T]:
        if self.answers is None:
            _pass_over(self.root)
        assert self.answers is not None
        return self.answers


_SCANS: list[Scan] = []


def over[T](root: Path) -> Callable[[Callable[[Parsed], T]], Scan[T]]:
    """Register the decorated function to run on every Python file under `root`."""
    def register(read: Callable[[Parsed], T]) -> Scan[T]:
        scan = Scan(root, read)
        _SCANS.append(scan)
        return scan
    return register


def _pass_over(root: Path) -> None:
    """Parse `root` once for every check on it that has no answer yet."""
    waiting = [scan for scan in _SCANS if scan.root == root and scan.answers is None]
    answers: list[dict] = [{} for _ in waiting]
    for path in py_files(root):
        parsed = Parsed(path)
        for scan, found in zip(waiting, answers, strict=True):
            found[path] = scan.read(parsed)
    for scan, found in zip(waiting, answers, strict=True):
        scan.answers = found


@cache
def py_files(root: Path) -> tuple[Path, ...]:
    """Every Python file under `root`, compiled leftovers excluded."""
    return tuple(sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts))


@cache
def static_texts(suffix: str) -> dict[str, str]:
    """The text of every console file ending in `suffix`, by its path relative to `static/`."""
    return {p.relative_to(STATIC).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(STATIC.rglob(f"*{suffix}")) if p.is_file()}
