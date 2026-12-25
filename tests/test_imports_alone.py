"""Every module under src/rsched imports ALONE, in an interpreter of its own — a module that
only imports after another one has been imported is a cycle waiting for the first process that
starts differently (two were introduced while packages were reworked and only a one-off script
ever found them), so each is imported in a child process that has imported nothing else, batched
over a few subprocess drivers to stay inside the fast suite's duration expectations, and a
failure names the module and the import chain. The run-gate kit's modules (scheduling/gates/kit)
are excluded with reason: they run as SCRIPTS inside the jail with the kit directory itself on
sys.path, so `kit_common` is a top-level name there by design and package-import aloneness is
not their contract.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"

#: Script-mode modules: run by path inside the gate jail, never imported as package members.
EXCLUDED_PREFIX = "rsched.scheduling.gates.kit"

#: How many driver subprocesses share the module list. Each forks one child per module, so the
#: interpreter startup is paid per BATCH while the import isolation is still per MODULE.
BATCHES = 8

#: Each driver forks one child per module; the child imports it alone and reports the failure
#: whole, because the traceback IS the import chain the test exists to show.
DRIVER = """
import importlib, importlib.util, os, sys, traceback
expected = sys.argv[1]
spec = importlib.util.find_spec("rsched")
resolved = (spec.origin or "") if spec else ""
if not resolved.startswith(expected):
    sys.exit("rsched resolves to " + resolved + ", not under " + expected
             + ": the driver would import another tree, so its verdict would be about that one")
failures = []
for name in sys.argv[2:]:
    pid = os.fork()
    if pid == 0:
        try:
            importlib.import_module(name)
        except BaseException:
            sys.stderr.write("FAILED " + name + "\\n" + traceback.format_exc() + "\\n")
            sys.stderr.flush()
            os._exit(1)
        os._exit(0)
    if os.waitpid(pid, 0)[1] != 0:
        failures.append(name)
if failures:
    sys.exit(1)
"""


def _modules() -> list[str]:
    names = []
    for path in sorted((SRC / "rsched").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(SRC).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        name = ".".join(parts)
        if not name.startswith(EXCLUDED_PREFIX):
            names.append(name)
    return names


def _env() -> dict[str, str]:
    """THIS tree's src/ leads the child's path: a bare interpreter would resolve `rsched`
    through the venv's editable install to the live tree and judge the wrong bytes (F495)."""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + (os.pathsep + env["PYTHONPATH"]
                                    if env.get("PYTHONPATH") else "")
    return env


def test_every_module_imports_alone() -> None:
    names = _modules()
    assert len(names) > 500, f"the walk found only {len(names)} modules — the tree moved?"
    batches = [names[i::BATCHES] for i in range(BATCHES)]
    procs = [subprocess.Popen([sys.executable, "-c", DRIVER, str(SRC), *batch],
                              stderr=subprocess.PIPE, text=True, env=_env())
             for batch in batches if batch]
    report = "".join(proc.communicate(timeout=240)[1] for proc in procs)
    assert all(proc.returncode == 0 for proc in procs), (
        "modules that do not import alone (the traceback is the import chain):\n" + report)


def test_the_checker_catches_a_module_that_cannot_import_alone() -> None:
    """The guard proves itself on a module that raises: a checker that reports success while
    its driver never ran would otherwise go green forever."""
    done = subprocess.run([sys.executable, "-c", DRIVER, str(SRC), "rsched.__no_such_module__"],
                          capture_output=True, text=True, timeout=60, check=False, env=_env())
    assert done.returncode == 1
    assert "FAILED rsched.__no_such_module__" in done.stderr
