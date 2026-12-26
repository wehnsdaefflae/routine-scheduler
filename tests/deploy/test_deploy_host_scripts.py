"""The deploy scripts a person runs by hand, driven against a temporary tree with stub commands:
none of them may lose or expose what it is given."""

from __future__ import annotations

import os
import re
import stat
import subprocess

import pytest

from deploy_state_builders import DEPLOY, instance_home, run_bundle
from helpers import write_executable

MARKER = "rsched remote-agent (agent)"
SSHD = "Port 22\nPermitRootLogin no\n"


@pytest.mark.parametrize("overwrites", [False, True])
def test_the_migration_bundle_is_readable_by_its_owner_alone(tmp_path, overwrites):
    """It carries the bearer tokens and every linked session, whatever the caller's umask is."""
    out = tmp_path / "bundle.tgz"
    if overwrites:
        out.touch()
        out.chmod(0o644)
    before = os.umask(0o022)
    try:
        proc = run_bundle(instance_home(tmp_path), out)
    finally:
        os.umask(before)
    assert proc.returncode == 0, proc.stderr
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


@pytest.fixture
def remote_host(tmp_path):
    """`setup-remote-agent-user.sh` on a host that is a directory: /etc/ssh is rewritten to a tree
    of the test's own, the root check is dropped, and every command that administers a machine is
    a stub. `sshd -t` answers with $SSHD_TEST_RC. Returns the config and a runner."""
    etc, bin_dir = tmp_path / "etc-ssh", tmp_path / "bin"
    etc.mkdir()
    config = etc / "sshd_config"
    config.write_text(SSHD, encoding="utf-8")
    text = (DEPLOY / "setup-remote-agent-user.sh").read_text(encoding="utf-8")
    root_check = "if [[ $EUID -ne 0 ]]; then"
    assert root_check in text and text.count("/etc/ssh") > 1
    script = tmp_path / "setup.sh"
    script.write_text(text.replace(root_check, "if false; then").replace("/etc/ssh", str(etc)),
                      encoding="utf-8")
    for name in ("getent", "useradd", "usermod", "passwd", "chown", "systemctl", "service", "sudo",
                 "id"):
        write_executable(bin_dir / name, "#!/bin/sh\nexit 0\n")
    write_executable(bin_dir / "install", '#!/bin/sh\nfor d; do :; done\nmkdir -p "$d"\n')
    write_executable(bin_dir / "sshd", "#!/bin/sh\nexit ${SSHD_TEST_RC:-0}\n")

    def run(sshd_rc: int = 0) -> subprocess.CompletedProcess:
        env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
               "AGENT_USER": "agent", "AGENT_HOME": str(tmp_path / "agent-home"),
               "AGENT_PUBKEY": "ssh-ed25519 AAAAtest", "SSHD_TEST_RC": str(sshd_rc)}
        return subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True,
                              timeout=60, check=False)

    return config, run


def test_a_block_sshd_rejects_is_taken_back_out(remote_host):
    config, run = remote_host
    proc = run(sshd_rc=1)
    assert proc.returncode == 1
    assert config.read_text(encoding="utf-8") == SSHD


def test_a_later_run_never_restores_the_first_runs_config(remote_host):
    """The script is safe to re-run, and by then the backup is old: a config broken by someone
    else's edit is reported, not replaced by one that lacks every edit made since."""
    config, run = remote_host
    assert run().returncode == 0
    edited = config.read_text(encoding="utf-8") + "AllowUsers admin\n"
    config.write_text(edited, encoding="utf-8")
    proc = run(sshd_rc=1)
    assert proc.returncode == 1
    assert "did not change" in proc.stderr
    assert config.read_text(encoding="utf-8") == edited


def test_the_uninstall_hint_removes_the_block_and_keeps_later_edits(remote_host):
    config, run = remote_host
    proc = run()
    assert proc.returncode == 0, proc.stderr
    assert MARKER in config.read_text(encoding="utf-8")
    with config.open("a", encoding="utf-8") as fh:
        fh.write("AllowUsers admin\n")
    hint = re.search(r"sudo (sed -i '[^']+' \S+)", proc.stdout)
    assert hint, proc.stdout
    subprocess.run(["bash", "-c", hint.group(1)], check=True, timeout=30)
    left = config.read_text(encoding="utf-8")
    assert left.replace("\n\n", "\n") == SSHD + "AllowUsers admin\n"
