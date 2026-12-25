"""The seeded utils (`util-seed/utils/<name>/main.py`) as modules a test can call into. A util is
a script outside any package, so it is loaded from its file.
"""

from __future__ import annotations

import importlib.util
import sys
from types import ModuleType

from rsched.core.paths import repo_root


def load_seed_util(name: str) -> ModuleType:
    """A fresh copy of the seeded util `name`, its module globals safe to patch."""
    source = repo_root() / "util-seed" / "utils" / name / "main.py"
    spec = importlib.util.spec_from_file_location(f"seed_util_{name.replace('-', '_')}", source)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module.__name__] = module      # dataclasses resolve their annotations through it
    spec.loader.exec_module(module)
    return module
