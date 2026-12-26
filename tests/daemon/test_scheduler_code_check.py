"""The checklist's look at the scheduler's own files: could a jailed command change one of them?"""

import os
import sysconfig

import pytest

from helpers import tmp_server
from rsched.daemon import postdeploy_probe
from rsched.daemon.postdeploy import FAIL, PASS, scheduler_code
from rsched.sandbox import owncode


def test_files_no_jail_can_write_pass():
    assert scheduler_code([], []).verdict == PASS


def test_a_scheduler_in_a_writable_folder_fails_and_is_named(tmp_path, monkeypatch):
    monkeypatch.setattr(owncode.sys, "prefix", str(tmp_path / "venv"))
    exposed = owncode.exposed([str(tmp_path)])
    assert str((tmp_path / "venv").resolve()) in exposed
    check = scheduler_code(exposed, [])
    assert check.verdict == FAIL and str(tmp_path / "venv") in check.detail


def test_a_hard_linked_package_fails_with_the_command_that_ends_it(tmp_path, monkeypatch):
    site = tmp_path / "site"
    site.mkdir()
    (site / "own.py").write_text("")
    (tmp_path / "cached.py").write_text("")
    os.link(tmp_path / "cached.py", site / "linked.py")
    monkeypatch.setattr(sysconfig, "get_path", lambda name: str(site))
    shared = owncode.shared_packages()
    assert shared == [str(site / "linked.py")]
    check = scheduler_code([], shared)
    assert check.verdict == FAIL and "uv sync --reinstall" in check.detail


@pytest.mark.parametrize(("shared", "verdict"), [([], PASS), (["/venv/a.py"], FAIL)])
def test_the_checklist_carries_the_verdict(tmp_path, monkeypatch, shared, verdict):
    monkeypatch.setattr(owncode, "exposed", lambda roots: [])
    monkeypatch.setattr(owncode, "shared_packages", lambda: shared)
    monkeypatch.setattr(postdeploy_probe, "read_status", lambda url, token: ({}, ""))
    checks, _ = postdeploy_probe.run_checks(tmp_server(tmp_path), "http://127.0.0.1:1", "test",
                                            wait_s=0)
    assert [c.verdict for c in checks if c.name == "scheduler-code"] == [verdict]
