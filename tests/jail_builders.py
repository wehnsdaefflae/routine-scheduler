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


def _run_jailed(spec: dict, code: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, WRAPPER, json.dumps(spec), "--",
                           sys.executable, "-c", code, *args],
                          capture_output=True, text=True, timeout=60, check=False)


def _base_spec(*extra_rw: str) -> dict:
    # enough to start CPython: its prefixes + system trees; /proc for the interpreter.
    # Deliberately NO blanket /tmp — pytest's tmp_path lives there, and these tests assert
    # that paths OUTSIDE the spec (the tmp_path fixtures) are invisible.
    ro = ["/usr", "/bin", "/lib", "/lib64", "/etc", "/proc", sys.prefix, sys.base_prefix]
    return {"ro": ro, "rw": ["/dev", *extra_rw], "net": True}
