"""Landlock jail builders: a base sandbox spec, one jailed run, and the skip for a kernel without
Landlock."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from rsched.sandbox import landlock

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


# The names these builders had; an importer still using one moves to the name on the right.
_run_jailed = run_jailed
_base_spec = base_spec
