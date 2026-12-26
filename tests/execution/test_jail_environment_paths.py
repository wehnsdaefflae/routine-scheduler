"""What a jailed command's environment says about code: where uv works, and that no import folder
is relative — the wrapper that closes the jail is Python, and starts in a folder a run may write."""

import os

from rsched.execution import childenv


def test_uvs_cache_is_the_jails_own_whatever_the_daemon_uses(monkeypatch):
    monkeypatch.setenv("HOME", "/home/someone")
    monkeypatch.setenv("UV_CACHE_DIR", "/home/someone/.cache/uv")
    assert childenv.scoped_env(set())["UV_CACHE_DIR"] == "/home/someone/.cache/rsched-uv"


def test_a_relative_import_folder_is_the_daemons_not_the_commands(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(["", "src", "/opt/lib"]))
    assert childenv.scoped_env(set())["PYTHONPATH"] == os.pathsep.join([f"{tmp_path}/src", "/opt/lib"])
    monkeypatch.setenv("PYTHONPATH", os.pathsep)
    assert "PYTHONPATH" not in childenv.scoped_env(set())
