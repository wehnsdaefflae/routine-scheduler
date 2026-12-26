"""The package layering: a package imports only from packages below it in `LAYERS`. The imports
that still point upward are listed in `layers_known.json`, and that list only ever shrinks.
"""

import ast
import json
from functools import cache
from pathlib import Path

from tree_index import SRC, Parsed, over, py_files

KNOWN_PATH = Path(__file__).with_name("layers_known.json")

#: Lowest first. A package may import any package named before it, and itself.
LAYERS: tuple[str, ...] = (
    "core", "health", "hooks", "git", "secrets", "connections", "config", "fleet", "endpoints",
    "redaction", "utils", "permissions", "sandbox", "execution", "machines", "library",
    "reminders", "items", "messages", "runs", "scheduling", "measures", "setup",
    "settings", "lint", "authoring", "playground", "engine", "readmodels", "daemon", "web", "cli",
)
RANK = {name: index for index, name in enumerate(LAYERS)}


def _package(path: Path) -> str:
    parts = path.relative_to(SRC).parts
    return parts[0] if len(parts) > 1 else ""


def _module(path: Path) -> str:
    dotted = ".".join(("rsched", *path.relative_to(SRC).with_suffix("").parts))
    return dotted.removesuffix(".__init__")


@cache
def _modules() -> frozenset[str]:
    return frozenset(_module(path) for path in py_files(SRC))


def _targets(node: ast.AST, here: list[str], modules: frozenset[str]) -> list[str]:
    """The `rsched` modules one import statement names, resolved from the importing package."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names if alias.name in modules]
    if not isinstance(node, ast.ImportFrom):
        return []
    if node.level:
        base = here[: len(here) - (node.level - 1)]
        target = ".".join(base + (node.module.split(".") if node.module else []))
    elif node.module and node.module.split(".")[0] == "rsched":
        target = node.module
    else:
        return []
    return [name if (name := f"{target}.{alias.name}") in modules else target
            for alias in node.names]


@over(SRC)
def _upward(file: Parsed) -> list[str]:
    """The `importer -> imported` pairs of one module that go against `LAYERS`."""
    modules = _modules()
    here = ["rsched", *file.path.relative_to(SRC).parts[:-1]]
    mine = _package(file.path)
    found = []
    for node in file.nodes:
        for target in _targets(node, here, modules):
            theirs = target.split(".")[1] if target.count(".") > 1 else ""
            if mine in RANK and theirs in RANK and RANK[mine] < RANK[theirs]:
                found.append(f"{_module(file.path)} -> {target}")
    return found


def upward_imports() -> set[str]:
    """Every pair, by module, that goes against `LAYERS`."""
    return {pair for found in _upward().values() for pair in found}


def test_every_package_has_a_layer():
    packages = {path.name for path in SRC.iterdir() if (path / "__init__.py").is_file()}
    assert packages == set(LAYERS)


#: Imported by module path from a routine's own script; it joins `measures` when that script moves.
PINNED_AT_THE_ROOT = {"changecontracts.py"}


def test_no_module_sits_outside_a_package():
    loose = {path.name for path in SRC.glob("*.py")} - {"__init__.py"}
    assert loose == PINNED_AT_THE_ROOT


def test_no_new_import_points_upward():
    known = set(json.loads(KNOWN_PATH.read_text(encoding="utf-8")))
    new = sorted(upward_imports() - known)
    assert not new, (
        "an import goes against the package layering (tests/policy/test_layers.py LAYERS) — move the "
        "shared piece down or pass it in, never add to the known list:\n  " + "\n  ".join(new))


def test_the_known_list_holds_no_import_that_is_gone():
    known = set(json.loads(KNOWN_PATH.read_text(encoding="utf-8")))
    gone = sorted(known - upward_imports())
    assert not gone, "drop these from tests/policy/layers_known.json — they no longer exist:\n  " + \
        "\n  ".join(gone)
