"""Which interpreter runs a routine's script: a dependency-free one needs no venv at all, and the venv the
others need lives inside `scripts/`, where a jailed build can create it."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from jail_builders import close_tmp, needs_landlock
from rsched.execution import process, scriptenv, scripts
from rsched.sandbox import ownseal, sandbox

NO_DEPS = '''# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""counter — a dependency-free script.

net: none
fs: roots
"""
import json
import sys

print(json.dumps({"executable": sys.executable, "args": sys.argv[1:]}))
'''

WITH_DEPS = (NO_DEPS.replace("# dependencies = []", '# dependencies = ["idna"]')
             .replace("counter —", "fetcher —"))


def _home(tmp_path: Path, script: str = NO_DEPS, name: str = "counter") -> Path:
    d = tmp_path / "a-routine"
    (d / "scripts").mkdir(parents=True)
    (d / "scripts" / f"{name}.py").write_text(script, encoding="utf-8")
    (tmp_path / "lib").mkdir(exist_ok=True)
    return d


def _writable(rw: list[str], path: Path) -> bool:
    """Is `path` writable under this mount — i.e. is any rw rule it or an ancestor of it?"""
    return any(path == Path(r) or path.is_relative_to(Path(r)) for r in rw)


def test_a_dependency_free_script_runs_on_the_system_interpreter(tmp_path):
    """No venv is built, and nothing is written to the routine's `.gitignore` to cover one."""
    d = _home(tmp_path)
    code, out, err = scripts.run_script(
        d, "counter", ["x"], policy=sandbox.SandboxPolicy(mode="off"),
        libraries_home=tmp_path / "lib")
    assert code == 0, err
    assert json.loads(out) == {"executable": sys.executable, "args": ["x"]}
    assert not list(d.glob("**/.venv")), "a venv was built for a script declaring no deps"
    assert not (d / ".gitignore").exists(), "nothing to ignore, so nothing is written"


def test_the_venv_a_dependency_carrying_script_needs_is_mounted_writable(tmp_path):
    """The routine directory itself is mounted list-only and a child that does not exist yet has no
    rule, so a `.venv` at the top could never be created; `scripts/` is an ordinary writable
    child."""
    d = _home(tmp_path, WITH_DEPS, "fetcher")
    ro: list[str] = []
    rw: list[str] = []
    ls: list[str] = []
    ownseal.mount_own_dir(sandbox.SandboxPolicy(own_dir=d), ro, rw, ls)
    assert _writable(rw, scriptenv.venv_dir(d)), "the script venv is unwritable in the jail"
    assert _writable(rw, scriptenv.venv_python(d))
    assert not _writable(rw, d / ".venv")
    assert str(d) in ls and str(d) not in ro


@needs_landlock
def test_the_kernel_lets_a_build_make_the_venv_in_scripts_and_not_at_the_top(tmp_path, monkeypatch):
    """The same placement, tried in a real jail."""
    close_tmp(monkeypatch)
    d = _home(tmp_path, WITH_DEPS, "fetcher")
    policy = sandbox.SandboxPolicy(mode="strict", own_dir=d)

    def _jailed_mkdir(target: Path) -> int:
        cmd = sandbox.wrap([sys.executable, "-c", f"import os; os.mkdir({str(target)!r})"],
                           policy=policy, libraries_home=tmp_path / "lib",
                           net=True, fs_roots=False, fs_paths=())
        return process.run_jailed(cmd, env=dict(os.environ), cwd=d, timeout=60).exit_code

    assert _jailed_mkdir(d / ".venv") != 0
    assert not (d / ".venv").exists()
    assert _jailed_mkdir(scriptenv.venv_dir(d)) == 0, "the venv's own directory is unwritable"
    assert scriptenv.venv_dir(d).is_dir()
