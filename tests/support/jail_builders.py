"""Landlock jail builders: a base sandbox spec, one jailed run, and the skip for a kernel without
Landlock."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from rsched.sandbox import landlock, sandbox

WRAPPER = str(Path(landlock.__file__).resolve())


needs_landlock = pytest.mark.skipif(
    landlock.abi_version() < 1, reason="kernel has no Landlock (or seccomp blocks it)")


def run_jailed(spec: dict, code: str, *args: str) -> subprocess.CompletedProcess:
    """Run `code` in a fresh interpreter behind the real Landlock wrapper, under `spec`."""
    return subprocess.run([sys.executable, WRAPPER, json.dumps(spec), "--",
                           sys.executable, "-c", code, *args],
                          capture_output=True, text=True, timeout=60, check=False)


def base_spec(*extra_rw: str) -> dict:
    """Enough to start CPython and nothing more. No blanket /tmp: pytest's tmp_path lives there,
    and these tests assert that a path OUTSIDE the spec is invisible."""
    ro = ["/usr", "/bin", "/lib", "/lib64", "/etc", "/proc", sys.prefix, sys.base_prefix]
    return {"ro": ro, "rw": ["/dev", *extra_rw], "net": True}


def close_tmp(monkeypatch, *, readable: bool = True) -> None:
    """Take the system temp roots, where a test's own files live, out of the jail toolchain's
    writable half, so that only a GRANT opens anything under `tmp_path`. `readable=False` takes
    them out of the readable half too."""
    toolchain = sandbox.toolchain
    scratch = Path(tempfile.gettempdir()).resolve()

    def closed() -> tuple[list[str], list[str]]:
        ro, rw = toolchain()
        over = [r for r in (*ro, *rw) if scratch.is_relative_to(Path(r).resolve())]
        kept = [r for r in ro if r not in over]
        return [*kept, *(over if readable else [])], [r for r in rw if r not in over]

    monkeypatch.setattr(sandbox, "toolchain", closed)


# The names these builders had; an importer still using one moves to the name on the right.
_run_jailed = run_jailed
_base_spec = base_spec
