"""A call the disk floor ended reaches the run as that and not as a failure of the command, and
reaches the operator through the health stream."""

from __future__ import annotations

import pytest

from fake_disk import GB, install
from helpers import health_events, run_context, server_config
from rsched.core import diskfloor, scratch
from rsched.engine.actions.executor import dispatch
from rsched.engine.observations.render import format_observation
from rsched.execution import process
from rsched.permissions.grantpolicy import GrantPolicy

QUITTER = '''"""quitter — exits with the code the disk floor reports.

usage: gu quitter --right-flag
tags: test
"""
import sys

sys.exit(122)
'''


@pytest.fixture
def floor_ctx(make_routine, tmp_path, monkeypatch):
    import os
    import shutil
    from pathlib import Path

    if not shutil.which("uv"):
        local_bin = Path.home() / ".local" / "bin"
        if not (local_bin / "uv").exists():
            pytest.skip("uv not available — run_util requires it")
        monkeypatch.setenv("PATH", f"{local_bin}:{os.environ.get('PATH', '')}")
    home = tmp_path / "libraries"
    (home / "utils" / "quitter").mkdir(parents=True)
    (home / "utils" / "quitter" / "main.py").write_text(QUITTER, encoding="utf-8")
    server = server_config(libraries_home=home, sandbox="off")
    server.routines_home = tmp_path / "rhome"
    return run_context(make_routine(slug="filler"), "20270102-120000", server=server,
                       grants=GrantPolicy(actions=frozenset({"shell", "write_util"})))


def test_a_shell_command_ended_at_the_floor_says_so_and_files_one_health_event(
        floor_ctx, tmp_path, monkeypatch):
    monkeypatch.setattr(diskfloor, "LOOK_EVERY_S", 0.05)
    with scratch.entered(floor_ctx.routine.dir, "20270102-120000"):
        disk = install(monkeypatch, free=20 * GB)
        disk.after_first = 2 * GB
        obs = dispatch({"kind": "shell", "command": "sleep 30", "timeout_s": 60}, floor_ctx)
    assert obs["exit"] == process.DISK_EXIT == 122
    assert obs["disk_floor"] is True and "timed_out" not in obs
    assert "under its floor of 5.0 GB" in format_observation(obs)
    events = health_events(tmp_path / "rhome")
    assert [e["event"] for e in events] == ["disk_floor"]
    assert (events[0]["kind"], events[0]["routine"]) == ("shell", "filler")
    assert "2.0 GB free" in events[0]["detail"]


def test_a_util_ended_at_the_floor_is_not_called_broken(floor_ctx, tmp_path):
    """The repair route would send the run to fix a util that did nothing wrong."""
    obs = dispatch({"kind": "util", "name": "quitter", "args": []}, floor_ctx)
    assert obs["exit"] == process.DISK_EXIT
    assert obs["disk_floor"] is True
    assert "usage" not in obs and "hint" not in obs
    assert [e["event"] for e in health_events(tmp_path / "rhome")] == ["disk_floor"]


def test_an_ordinary_failure_is_not_the_floors(floor_ctx, tmp_path):
    obs = dispatch({"kind": "shell", "command": "exit 3"}, floor_ctx)
    assert obs["exit"] == 3 and "disk_floor" not in obs
    assert not health_events(tmp_path / "rhome")
