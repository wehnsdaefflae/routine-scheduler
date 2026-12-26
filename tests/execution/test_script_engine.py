"""WHICH scheduler a declared script imports: the package of the engine that starts it, even where
the interpreter has another `rsched` installed. Here it has one, without the API; everywhere else
in the suite the installed package is the one under test, and the two cannot be told apart."""

from __future__ import annotations

import json
import subprocess
import sys
import sysconfig
import venv
from pathlib import Path

import pytest

from gate_admission import script
from jail_builders import needs_landlock
from rsched.execution import scripts
from rsched.sandbox import sandbox
from rsched.scheduling.gates import prepare

HEADER = '"""admit — which scheduler answers?\n\nuses: rsched-api\nnet: none\n"""\n'
WHICH = ("import json\nimport rsched\nfrom rsched.api import DEFAULT_BUDGETS\n"
         "print(json.dumps([rsched.__file__, bool(DEFAULT_BUDGETS)]))\n")


@pytest.fixture
def other_install(tmp_path, monkeypatch):
    """Run scripts on an interpreter whose installed `rsched` is a decoy without `rsched.api`,
    beside the engine's real third-party packages. PYTHONPATH would hide the decoy."""
    home = tmp_path / "other-venv"
    venv.create(home, symlinks=True)
    python = home / "bin" / "python"
    site = Path(sysconfig.get_path("purelib", vars={"base": str(home)}))
    (site / "rsched").mkdir()
    (site / "rsched" / "__init__.py").write_text('__version__ = "0.0.1"\n', encoding="utf-8")
    (site / "engine.pth").write_text(sysconfig.get_path("purelib") + "\n", encoding="utf-8")
    monkeypatch.delenv("PYTHONPATH", raising=False)
    monkeypatch.setattr(sys, "executable", str(python))
    found = subprocess.run([python, "-c", "import pydantic, rsched; print(rsched.__file__)"],
                           capture_output=True, text=True, check=True).stdout.strip()
    assert found == str(site / "rsched" / "__init__.py")


def _script_action(cfg, server) -> tuple[int, str, str]:
    server.libraries_home.mkdir(exist_ok=True)
    return scripts.run_script(cfg.dir, "admit", ["one", "two"],
                              libraries_home=server.libraries_home,
                              policy=sandbox.SandboxPolicy(mode="strict", own_dir=cfg.dir))


def _gate_predicate(cfg, server) -> tuple[int, str, str]:
    cmd, env = prepare.prepare_script(cfg, server)
    done = subprocess.run([*cmd, "one", "two"], env=env, cwd=cfg.dir, capture_output=True,
                          text=True, timeout=60, check=False)
    return done.returncode, done.stdout, done.stderr


STARTERS = pytest.mark.parametrize("start", [_script_action, _gate_predicate])


@pytest.mark.slow     # waits for a second engine and its jailed script
@needs_landlock
@pytest.mark.usefixtures("other_install")
@STARTERS
def test_a_declared_script_imports_the_engine_that_starts_it(setup_gate, start):
    cfg, server, _ = setup_gate
    script(cfg, HEADER + WHICH)
    code, out, err = start(cfg, server)
    assert code == 0, err
    assert json.loads(out) == [str(sandbox.engine_package() / "__init__.py"), True]


@needs_landlock
@STARTERS
def test_a_declared_script_is_still_the_main_program(setup_gate, start):
    """Its arguments, its own name and folder, its siblings, and nothing it did not define."""
    cfg, server, _ = setup_gate
    (cfg.dir / "scripts" / "sibling.py").write_text("WORD = 'here'\n", encoding="utf-8")
    script(cfg, HEADER + (
        "before = sorted(n for n in globals() if not n.startswith('__'))\n"
        "import json, sys\nfrom sibling import WORD\n"
        "print(json.dumps([before, WORD, __name__, __file__, sys.argv, sys.path[0],\n"
        "                  sys.modules['__main__'].WORD, __doc__[:5]]))\nsys.exit(3)\n"))
    code, out, err = start(cfg, server)
    assert code == 3, err
    path = str(cfg.dir / "scripts" / "admit.py")
    assert json.loads(out) == [[], "here", "__main__", path, [path, "one", "two"],
                               str(cfg.dir / "scripts"), "here", "admit"]
