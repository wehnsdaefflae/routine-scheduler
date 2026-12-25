"""Every module under src/rsched imports ALONE, in an interpreter of its own — a module that
only imports after another one has been imported is a cycle waiting for the first process that
starts differently, so each is imported in a child process that has imported nothing else,
batched over as many subprocess drivers as this worker's CPU share allows, and a failure names
the module and the import chain. The run-gate kit's modules (scheduling/gates/kit) are excluded
with reason: they run as SCRIPTS inside the jail with the kit directory itself on sys.path, so
`kit_common` is a top-level name there by design and package-import aloneness is not their
contract.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"

#: Script-mode modules: run by path inside the gate jail, never imported as package members.
EXCLUDED_PREFIX = "rsched.scheduling.gates.kit"

#: How long ONE chunk may take. Past this its driver is killed BY PROCESS GROUP and the case
#: fails saying so: a timeout that only stops waiting leaves its forks running against whatever
#: else the suite is doing. Generous against a loaded box; the suite's own `timeout = 300`
#: would otherwise kill the case without taking the forks.
CHUNK_DEADLINE_S = 240


#: How many CHUNKS the module list is split into — one test case each, so xdist spreads them
#: over its workers and no single case carries the whole walk. The work is serial per chunk
#: (one fork per module, each paying its own import), so the chunk count is what bounds a
#: case's duration against the suite's "well under a minute": twelve chunks of ~63 modules.
CHUNKS = 12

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
# Up to IN_FLIGHT children at once: each still imports ALONE (a fork of a driver that has
# imported nothing), and the chunk's wall time is a fraction of its serial cost.
IN_FLIGHT = 3
failures, live = [], {}
def reap(block):
    while live and (block or len(live) >= IN_FLIGHT):
        pid, status = os.waitpid(-1, 0)
        name = live.pop(pid, None)
        if status and name:
            failures.append(name)
        block = block and bool(live)
for name in sys.argv[2:]:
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


@pytest.mark.parametrize("chunk", range(CHUNKS))
def test_every_module_imports_alone(chunk: int) -> None:
    """One chunk of the tree per case, so xdist spreads the walk and no case carries all of it.
    The driver runs in a SESSION of its own, so a case that overruns kills its forks with it
    instead of leaving hundreds running against whatever else the suite is doing."""
    names = _modules()
    assert len(names) > 500, f"the walk found only {len(names)} modules — the tree moved?"
    batch = names[chunk::CHUNKS]
    proc = subprocess.Popen([sys.executable, "-c", DRIVER, str(SRC), *batch],
                            stderr=subprocess.PIPE, text=True, env=_env(),
                            start_new_session=True)
    try:
        report = proc.communicate(timeout=CHUNK_DEADLINE_S)[1]
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=30)
        if proc.stderr is not None:
            proc.stderr.close()
        pytest.fail(f"chunk {chunk} ({len(batch)} modules) did not finish within "
                    f"{CHUNK_DEADLINE_S}s; its driver was killed with its forks")
    assert proc.returncode == 0, (
        "modules that do not import alone (the traceback is the import chain):\n" + report)


def test_the_checker_catches_a_module_that_cannot_import_alone() -> None:
    """The guard proves itself on a module that raises: a checker that reports success while
    its driver never ran would otherwise go green forever."""
    done = subprocess.run([sys.executable, "-c", DRIVER, str(SRC), "rsched.__no_such_module__"],
                          capture_output=True, text=True, timeout=60, check=False, env=_env())
    assert done.returncode == 1
    assert "FAILED rsched.__no_such_module__" in done.stderr
