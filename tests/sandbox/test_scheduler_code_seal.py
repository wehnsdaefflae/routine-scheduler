"""No jailed command may change a file the unjailed scheduler executes: its interpreter's standard
library, its packages under any name they have, its source. The attack is performed, in a strict
jail, on this machine's own files and on a home laid out as uv lays out a host install."""

from __future__ import annotations

import json
import os
import sys
import sysconfig
import tempfile
from pathlib import Path

import pytest
import yaml

import rsched
from helpers import needs_uv
from jail_builders import needs_landlock
from rsched.execution import process, shellrun, utils_run
from rsched.sandbox import owncode, sandbox
from rsched.sandbox.microvm import microvm
from rsched.utils import library

#: Opens each path for writing and changes nothing; prints those that opened.
OPEN_FOR_WRITING = """
import json, sys
opened = []
for path in sys.argv[1:]:
    try:
        open(path, "r+b").close()
    except OSError:
        continue
    opened.append(path)
print(json.dumps(opened))
"""


def _opened(paths, libraries: Path) -> list[str]:
    """Which of `paths` a command in a strict jail without any grant can open for writing."""
    cmd = sandbox.wrap([sys.executable, "-I", "-c", OPEN_FOR_WRITING, *map(str, paths)],
                       policy=sandbox.SandboxPolicy(mode="strict"), libraries_home=libraries,
                       net=True, fs_roots=True, fs_paths=())
    res = process.run_jailed(cmd, env=dict(os.environ), cwd=libraries, timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def _file(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


# ---- this machine's own files ------------------------------------------------------------------


def _names_in_uv_cache(module: Path) -> list[Path]:
    """The names uv's shared cache has for the installed `module` — its hard links."""
    archives = Path.home() / ".cache" / "uv" / "archive-v0"
    inside = module.relative_to(sysconfig.get_path("purelib"))
    return [p for p in archives.glob(f"*/{inside}") if p.samefile(module)]


@needs_landlock
def test_a_jail_opens_none_of_the_running_schedulers_files_for_writing(tmp_path):
    module = Path(yaml.__file__)
    ours = [Path(json.__file__), module, *_names_in_uv_cache(module), Path(rsched.__file__)]
    shared_tmp = [Path(tempfile.gettempdir()).resolve(), Path("/var/tmp")]  # noqa: S108 — the roots every jail may write
    if any(p.resolve().is_relative_to(root) for p in ours for root in shared_tmp):
        pytest.skip("this checkout or its interpreter lies in the temporary folder")
    assert _opened(ours, tmp_path) == []


# ---- a host install, laid out by hand ----------------------------------------------------------


@pytest.fixture
def host(tmp_path, monkeypatch):
    """A home as uv leaves it on a host install, the only one the jail knows: the interpreter under
    `~/.local/share/uv`, a package of the scheduler's venv hard-linked to `~/.cache/uv`."""
    home, scratch = tmp_path / "home", tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("UV_CACHE_DIR", raising=False)
    monkeypatch.delenv("UV_PYTHON_INSTALL_DIR", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setattr(sandbox, "SYSTEM_RW", ("/dev",))
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(scratch))
    monkeypatch.setattr(owncode, "venv_is_ours", lambda: True)
    _file(home / ".local/share/uv/python/cpython/lib/python3.12/json/__init__.py")
    cached = _file(home / ".cache/uv/archive-v0/abc/yaml/__init__.py")
    installed = home / "checkout/.venv/lib/python3.12/site-packages/yaml/__init__.py"
    installed.parent.mkdir(parents=True)
    os.link(cached, installed)
    _file(home / ".cache/ms-playwright/chromium/chrome")
    _file(home / ".ssh/id_ed25519")
    return home


@needs_landlock
def test_a_host_installs_interpreter_and_packages_cannot_be_opened_for_writing(host, tmp_path):
    ours = [host / ".local/share/uv/python/cpython/lib/python3.12/json/__init__.py",
            host / ".cache/uv/archive-v0/abc/yaml/__init__.py",
            host / "checkout/.venv/lib/python3.12/site-packages/yaml/__init__.py"]
    assert _opened(ours, tmp_path) == []


@needs_landlock
def test_the_rest_of_the_cache_stays_writable_and_a_planted_link_opens_nothing(host, tmp_path):
    browser = host / ".cache/ms-playwright/chromium/chrome"
    (host / ".cache/planted").symlink_to(host / ".ssh")
    assert _opened([browser, host / ".ssh/id_ed25519"], tmp_path) == [str(browser)]


@needs_landlock
def test_where_the_image_owns_the_packages_the_cache_is_one_writable_folder(host, tmp_path,
                                                                            monkeypatch):
    """uv's cache then feeds the jails alone, and a tool may make itself a new folder in `~/.cache`."""
    monkeypatch.setattr(owncode, "venv_is_ours", lambda: False)
    res = shellrun.run_shell("mkdir ~/.cache/voices && touch ~/.cache/voices/one",
                             policy=sandbox.SandboxPolicy(mode="strict"),
                             libraries_home=tmp_path, cwd=tmp_path)
    assert res["exit"] == 0, res["stderr"]


@pytest.mark.parametrize(("variable", "value", "sealed"), [
    ("UV_CACHE_DIR", ".cache/mine/uv", "mine"),
    ("XDG_CACHE_HOME", ".cache/xdg", "xdg"),
])
def test_a_shared_cache_put_elsewhere_is_left_out_there(host, monkeypatch, variable, value, sealed):
    (host / value).mkdir(parents=True)
    monkeypatch.setenv(variable, str(host / value))
    opened = {Path(p).name for p in owncode.writable(host / ".cache")}
    assert not {sealed, "uv"} & opened     # the venv may still be linked to the default one
    assert "ms-playwright" in opened


def test_an_interpreter_inside_the_cache_is_left_out_too(host, monkeypatch):
    base = host / ".cache/pythons/cpython"
    base.mkdir(parents=True)
    monkeypatch.setattr(sys, "base_prefix", str(base))
    assert {Path(p).name for p in owncode.writable(host / ".cache")} == {"ms-playwright"}


# ---- utils and shell commands keep building environments ---------------------------------------

UTIL = ('# /// script\n# dependencies = []\n# ///\n"""plainish — fixture util.\n\n'
        "usage:\n  gu plainish [--json]\ncalls: (none)\nsecrets: (none)\ntags: t\n"
        'net: none\nfs: none\n"""\nprint("built")\n')


@needs_landlock
@needs_uv
def test_a_util_and_a_shell_command_use_the_jails_own_uv_cache(host, tmp_path):
    lib = tmp_path / "lib"
    library.ensure_library(lib)
    library.write_util_file(lib, "plainish", UTIL)
    policy = sandbox.SandboxPolicy(mode="strict", write_roots=(tmp_path / "work",))
    code, out, err = utils_run.run_util(lib, "plainish", [], policy=policy)
    assert (code, out.strip()) == (0, "built"), err
    res = shellrun.run_shell(f"uv venv --python {sys.executable} {tmp_path}/work/venv && uv cache dir",
                             policy=policy, libraries_home=lib, cwd=tmp_path / "work")
    assert res["exit"] == 0, res["stderr"]
    assert Path(res["stdout"].strip()) == owncode.jail_uv_dir(host)
    assert sorted(p.name for p in (host / ".cache/uv").iterdir()) == ["archive-v0"]


def test_a_guest_gets_the_cache_as_one_overlay(host, monkeypatch):
    """Entry by entry, each would be a share of its own, writable on the host."""
    ro, rw = sandbox.toolchain()
    table, _shares = microvm.compose({"ro": ro, "rw": rw}, None)
    assert [(path, how) for _tag, path, how in table if "/.cache" in path] \
        == [(str(host / ".cache"), "ov")]


@needs_landlock
def test_a_guest_writes_a_granted_folder_inside_the_cache_on_the_host(host, tmp_path):
    """The caches' own entries stay in guest memory; a folder a routine was granted does not."""
    grants = (host / ".cache/ms-playwright", host / ".cache/deep/er", host / ".local/state/mine")
    cmd = sandbox.wrap(["true"], policy=sandbox.SandboxPolicy(mode="strict", write_roots=grants),
                       libraries_home=tmp_path, net=True, fs_roots=True, fs_paths=())
    spec = microvm._spec(cmd)
    assert spec is not None
    table, _shares = microvm.compose(spec, None)
    assert {path for _tag, path, how in table if how == "rw"} >= {str(g) for g in grants}
    assert (str(host / ".cache"), "ov") in [(path, how) for _tag, path, how in table]
