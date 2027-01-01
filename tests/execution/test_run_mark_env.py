"""The run mark reaches every jailed command: it is what the daemon finds a leftover process by,
so an environment built without it would hide that process.
"""

from __future__ import annotations

from rsched.core import leftovers
from rsched.execution import childenv


def test_every_command_environment_carries_the_run_mark(tmp_path, monkeypatch):
    """The three builders a command's environment comes from: a util's, a bare scoped one, and
    a dependency install's.
    """
    mark = leftovers.run_mark(str(tmp_path / "r"), "20260101-000000")
    monkeypatch.setenv(leftovers.RUN_MARK, mark)
    assert childenv.scoped_env(set())[leftovers.RUN_MARK] == mark
    assert childenv.build_environ()[leftovers.RUN_MARK] == mark
    assert childenv.util_env(tmp_path, "some-util")[leftovers.RUN_MARK] == mark
