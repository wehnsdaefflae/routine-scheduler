"""One path for a routine's own gate predicate, wherever it is named. A person told another one
writes a file nothing reads, and a gate that never gates looks like one that admits everything.
"""

from __future__ import annotations

import pytest

from rsched.scheduling.gates.admit_script import ADMIT
from tree_index import ROOT, STATIC


@pytest.mark.parametrize("path", [STATIC / "views/routine/settings/gate-script.js",
                                  ROOT / "docs/run-gates.md"], ids=lambda p: p.name)
def test_the_predicate_is_named_where_the_daemon_reads_it(path):
    assert f"scripts/{ADMIT}.py" in path.read_text(encoding="utf-8")
