"""The `gu` dispatcher as tracked repo code (`util-seed/gu`): `gu` is what every `util` action
ultimately invokes, and what reads a util's `net:`/`secrets:` header — the declarations that
decide which network access and which credentials fold into its sandbox.
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

from rsched.core.paths import repo_root

GU = repo_root() / "util-seed" / "gu"


# ------------------------------------------------------------------ the tracked file itself

def test_the_tracked_dispatcher_parses_and_answers_as_an_executable():
    """It is the live executable's source, not a description of it: it parses, and running it
    the way PATH runs it answers."""
    source = GU.read_text(encoding="utf-8")
    ast.parse(source)
    assert source.startswith("#!/usr/bin/env python3")
    r = subprocess.run([sys.executable, str(GU), "--help"],
                       capture_output=True, text=True, check=False, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "gu — dispatcher for the global utils library" in r.stdout


# ------------------------------------------------- what it decides about secrets and network

def _util_source(*, net: str | None = "none", secrets: str = "(none)", body: str = "",
                 fs: str | None = "none", calls: str = "(none)", name: str = "probe") -> str:
    """A fixture util that lints CLEAN but for whatever the caller changes."""
    lines = ["# /// script", '# requires-python = ">=3.12"', "# dependencies = []", "# ///",
             f'"""{name} — a fixture util for the dispatcher\'s header gate.', "",
             f"usage: gu {name} [--json] [--selftest]", f"calls: {calls}", "tags: fixture"]
    if fs is not None:
        lines.append(f"fs: {fs}")
    if net is not None:
        lines.append(f"net: {net}")
    lines += [f"secrets: {secrets}", '"""', body]
    return "\n".join(lines) + "\n"


def _library(tmp_path, **sources: str) -> Path:
    """A throwaway library holding these utils, name to source."""
    home = tmp_path / "lib"
    for name, source in sources.items():
        main_py = home / "utils" / name / "main.py"
        main_py.parent.mkdir(parents=True)
        main_py.write_text(source, encoding="utf-8")
    return home


def _gu(home: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(GU), *args], capture_output=True, text=True,
                          check=False, timeout=60,
                          env={**os.environ, "GLOBAL_UTILS_HOME": str(home), **env})


def _lint(tmp_path, source: str) -> tuple[int, str]:
    """`gu lint probe` against a throwaway library holding exactly that util. No util is ever
    executed (lint only reads) and nothing touches the network."""
    home = _library(tmp_path, probe=source)
    r = _gu(home, "lint", "probe")
    return r.returncode, r.stdout + r.stderr


def test_a_clean_header_lints_clean(tmp_path):
    """The baseline the other cases are measured against — otherwise a green/red could come
    from anything in the fixture."""
    code, out = _lint(tmp_path, _util_source())
    assert code == 0, out
    assert "probe: ok" in out


SECRET_READ = 'import os\nTOKEN = os.environ["PROBE_API_TOKEN"]\n'


def test_a_credential_read_that_is_not_declared_is_refused(tmp_path):
    """The sandbox injects only DECLARED secrets, so an undeclared read arrives empty — the
    dispatcher is where that disagreement is caught."""
    code, out = _lint(tmp_path, _util_source(secrets="(none)", body=SECRET_READ))
    assert code == 1
    assert "PROBE_API_TOKEN" in out
    assert "injects only DECLARED secrets" in out


@pytest.mark.parametrize("declared", ["PROBE_API_TOKEN", "PROBE_API_TOKEN?", "probe_api_token"])
def test_a_declared_credential_passes_however_it_is_spelled(tmp_path, declared):
    """A trailing `?` marks an OPTIONAL secret and is part of the DECLARATION, not of the
    variable name; the engine compares case-insensitively."""
    code, out = _lint(tmp_path, _util_source(secrets=declared, body=SECRET_READ))
    assert code == 0, out
    assert "probe: ok" in out


@pytest.mark.parametrize("net", [None, "maybe", ""])
def test_network_access_must_be_declared_as_one_of_the_two_values(tmp_path, net):
    """Undeclared is DENIED at run time (fail closed), so a util that declares nothing lints
    red here instead of failing mysteriously inside the jail."""
    code, out = _lint(tmp_path, _util_source(net=net))
    assert code == 1
    assert "denies ALL TCP" in out


@pytest.mark.parametrize("net", ["outbound", "none"])
def test_the_two_network_values_are_accepted(tmp_path, net):
    code, out = _lint(tmp_path, _util_source(net=net))
    assert code == 0, out


@pytest.mark.parametrize(("fs", "why"), [(None, "missing 'fs:' line"),
                                         ("rw data", "must be an absolute path"),
                                         ("none, roots", "cannot be combined")])
def test_filesystem_needs_must_be_declared_in_the_engines_grammar(tmp_path, fs, why):
    """The engine refuses to save such a util, and its jail mounts nothing for one."""
    code, out = _lint(tmp_path, _util_source(fs=fs))
    assert code == 1
    assert why in out


@pytest.mark.parametrize("calls", ["(none)", "none", "None"])
def test_a_util_that_calls_nothing_may_spell_it_any_way_the_engine_reads(tmp_path, calls):
    code, out = _lint(tmp_path, _util_source(calls=calls))
    assert code == 0, out


def test_a_secret_bound_to_a_listed_verb_is_declared(tmp_path):
    source = _util_source(secrets="PROBE_API_TOKEN@get", body=SECRET_READ)
    code, out = _lint(tmp_path, source.replace("usage: gu probe", "usage: gu probe get"))
    assert code == 0, out
    code, out = _lint(tmp_path / "unlisted", source)
    assert code == 1
    assert "PROBE_API_TOKEN@get" in out


def test_a_docstring_the_engine_cannot_see_is_refused(tmp_path):
    """The engine reads the header between triple double quotes and nowhere else."""
    code, out = _lint(tmp_path, _util_source().replace('"""', "'''"))
    assert code == 1
    assert "every declaration in it is lost" in out


# ------------------------------------------------------------------ the library's own verbs

def test_a_staged_candidate_is_reachable_by_name_and_never_listed(tmp_path):
    staged = "staging--probe-1-ab"
    home = _library(tmp_path, probe=_util_source(),
                    **{staged: _util_source(name=staged, body='A = ["gu", "probe"]\n')})
    for args in (["list"], ["lint"], ["deps", "probe"]):
        assert "staging--" not in _gu(home, *args).stdout, args
    assert f"{staged}: FAIL" in _gu(home, "lint", staged).stdout


def _git(home: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(home), *args], capture_output=True, text=True,
                          check=True, timeout=60).stdout


def test_removing_a_util_commits_that_util_alone(tmp_path):
    """Another util's unfinished edit is not swept into the removal's commit."""
    home = _library(tmp_path, probe=_util_source(), other=_util_source(name="other"))
    _git(home, "init", "-q")
    for key in ("user.name", "user.email"):
        _git(home, "config", key, "t")
    _git(home, "add", "-A")
    _git(home, "commit", "-q", "-m", "start")
    (home / "utils/other/main.py").write_text("half an edit", encoding="utf-8")
    (home / "loose.txt").write_text("x", encoding="utf-8")

    done = _gu(home, "remove", "probe")

    assert done.returncode == 0, done.stderr
    assert not (home / "utils/probe").exists()
    assert _git(home, "show", "--name-only", "--format=%s", "HEAD").split("\n\n") == [
        "remove probe", "utils/probe/main.py\n"]
    assert _git(home, "status", "--porcelain").splitlines() == [
        " M utils/other/main.py", "?? loose.txt"]


def test_removing_a_util_that_was_only_staged_leaves_nothing_to_commit_later(tmp_path):
    home = _library(tmp_path, probe=_util_source())
    _git(home, "init", "-q")
    _git(home, "add", "-A")
    assert _gu(home, "remove", "probe").returncode == 1      # no commit ever held it
    assert not (home / "utils/probe").exists()
    assert _git(home, "status", "--porcelain") == ""


def test_a_util_something_still_calls_is_not_removed(tmp_path):
    caller = _util_source(name="caller", calls="probe", body='A = ["gu", "probe"]\n')
    home = _library(tmp_path, probe=_util_source(), caller=caller)
    done = _gu(home, "remove", "probe")
    assert (done.returncode, done.stdout) == (1, "")
    assert "still called by: caller" in done.stderr
    assert (home / "utils/probe/main.py").is_file()


def test_a_call_hands_its_arguments_streams_and_exit_code_through(tmp_path):
    home = _library(tmp_path, probe=_util_source())
    uv = tmp_path / "bin" / "uv"
    uv.parent.mkdir()
    uv.write_text('#!/bin/sh\necho "$@"\necho warned >&2\nexit 7\n', encoding="utf-8")
    uv.chmod(0o755)
    path = f"{uv.parent}{os.pathsep}{os.environ['PATH']}"
    script = home / "utils/probe/main.py"
    done = _gu(home, "probe", "a b", "--json", PATH=path)
    assert (done.returncode, done.stdout, done.stderr) == (
        7, f"run --script {script} a b --json\n", "warned\n")
    assert _gu(home, "help", "probe", PATH=path).stdout == f"run --script {script} --help\n"


@pytest.mark.parametrize("args", [["nope"], ["help"], ["help", "nope"], ["lint", "nope"],
                                  ["deps"], ["deps", "nope"], ["remove"], ["remove", "nope"]])
def test_a_call_gu_cannot_act_on_exits_two_and_says_why(tmp_path, args):
    home = _library(tmp_path, probe=_util_source())
    done = _gu(home, *args)
    assert (done.returncode, done.stdout) == (2, "")
    assert done.stderr


def test_a_missing_library_exits_two(tmp_path):
    done = _gu(tmp_path / "absent", "list")
    assert (done.returncode, done.stdout) == (2, "")
    assert "does not exist" in done.stderr
