"""Every module under src/rsched imports ALONE, in a process that has imported no other module of
the package: one that only imports after another is a cycle waiting for the first process that
starts differently. The run-gate kit (scheduling/gates/kit) is excluded: its modules run as
SCRIPTS inside the jail with the kit directory on sys.path, never as package members."""

from __future__ import annotations

import ast
import contextlib
import os
import signal
import subprocess
import sys

import pytest

from tree_index import ROOT, SRC, Parsed, over

EXCLUDED_PREFIX = "rsched.scheduling.gates.kit"

#: How long ONE chunk may take. Past this its driver is killed BY PROCESS GROUP and the case
#: fails saying so: a timeout that only stops waiting leaves its forks running against whatever
#: else the suite is doing.
CHUNK_DEADLINE_S = 240

#: How many CHUNKS the module list is split into, one case each, so that no single case carries
#: the whole walk.
CHUNKS = 4

#: Each driver imports the THIRD-PARTY packages the tree names once, then forks one child per
#: module: the child still imports its `rsched` module alone and pays only for the package's own
#: code. A failure is reported whole, because the traceback IS the import chain.
DRIVER = """
import contextlib, importlib, importlib.util, os, sys, traceback
expected, third_party, *names = sys.argv[1:]
spec = importlib.util.find_spec("rsched")
resolved = (spec.origin or "") if spec else ""
if not resolved.startswith(expected):
    sys.exit("rsched resolves to " + resolved + ", not under " + expected
             + ": the driver would import another tree, so its verdict would be about that one")
for name in third_party.split(","):
    with contextlib.suppress(ImportError):       # an optional dependency, guarded where used
        importlib.import_module(name)
ours = [name for name in sys.modules if name.partition(".")[0] == "rsched"]
if ours:
    sys.exit("the driver already holds " + ", ".join(ours) + ": no child would import alone")
IN_FLIGHT = 3
failures, live = [], {}
def reap(block):
    while live and (block or len(live) >= IN_FLIGHT):
        pid, status = os.waitpid(-1, 0)
        name = live.pop(pid, None)
        if status and name:
            failures.append(name)
        block = block and bool(live)
for name in names:
    reap(False)
    pid = os.fork()
    if pid == 0:
        try:
            importlib.import_module(name)
        except BaseException:
            sys.stderr.write("FAILED " + name + "\\n" + traceback.format_exc() + "\\n")
            sys.stderr.flush()
            os._exit(1)
        os._exit(0)
    live[pid] = name
reap(True)
if failures:
    sys.exit(1)
"""


def _module(file: Parsed) -> str:
    parts = file.path.relative_to(SRC.parent).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


@over(SRC)
def _imports(file: Parsed) -> tuple[str, set[str]]:
    """One module's dotted name, and the third-party modules it imports anywhere."""
    named = {node.module for node in file.nodes
             if isinstance(node, ast.ImportFrom) and node.module and not node.level}
    named |= {alias.name for node in file.nodes if isinstance(node, ast.Import)
              for alias in node.names}
    own = {"rsched", *sys.stdlib_module_names}
    return _module(file), {name for name in named if name.partition(".")[0] not in own}


def _modules() -> list[str]:
    return [name for name, _ in _imports().values() if not name.startswith(EXCLUDED_PREFIX)]


def _drive(names: list[str]) -> subprocess.Popen:
    """The driver over `names`, in a SESSION of its own. THIS tree's src/ leads its path: a bare
    interpreter resolves `rsched` through the venv's editable install, to another tree."""
    third_party = sorted(set().union(*(found for name, found in _imports().values()
                                       if not name.startswith(EXCLUDED_PREFIX))))
    src = str(ROOT / "src")
    path = os.pathsep.join(filter(None, (src, os.environ.get("PYTHONPATH"))))
    return subprocess.Popen([sys.executable, "-c", DRIVER, src, ",".join(third_party), *names],
                            stderr=subprocess.PIPE, text=True, start_new_session=True,
                            env={**os.environ, "PYTHONPATH": path})


@pytest.mark.parametrize("chunk", range(CHUNKS))
def test_every_module_imports_alone(chunk: int) -> None:
    names = _modules()
    assert len(names) > 500, f"the walk found only {len(names)} modules — the tree moved?"
    batch = names[chunk::CHUNKS]
    proc = _drive(batch)
    try:
        report = proc.communicate(timeout=CHUNK_DEADLINE_S)[1]
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate(timeout=30)
        pytest.fail(f"chunk {chunk} ({len(batch)} modules) did not finish within "
                    f"{CHUNK_DEADLINE_S}s; its driver was killed with its forks")
    assert proc.returncode == 0, (
        "modules that do not import alone (the traceback is the import chain):\n" + report)


def test_the_checker_names_each_module_that_cannot_import() -> None:
    """A driver that never ran, or stopped at the first failure, would otherwise go green or
    hide the rest."""
    proc = _drive(["rsched.__none_a__", "rsched.core.paths", "rsched.__none_b__"])
    report = proc.communicate(timeout=60)[1]
    assert proc.returncode == 1
    assert sorted(line for line in report.splitlines() if line.startswith("FAILED ")) == [
        "FAILED rsched.__none_a__", "FAILED rsched.__none_b__"]
