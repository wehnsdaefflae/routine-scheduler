"""The host's desktop-to-machine migration script does its steps, and only its steps."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "deploy" / "machine" / "migrate-from-desktop.sh"
TRANSFORM = REPO / "deploy" / "machine" / "override_to_machine.py"

OVERRIDE = """services:
  rsched:
    volumes: &workspaces
      - type: bind
        source: ${RSCHED_HOME}/git-repos/demo
        target: /home/operator/git-repos/demo
    mem_limit: 5g
    # KVM for runs (2026-11-21, D301(b) -- unblocks D170 phase 1).
    devices:
      - /dev/kvm
  desktop:
    volumes: *workspaces
    # The agent desktops (2026-10-07): DESKTOP_MAX_VMS (2) guests.
    mem_limit: 6g
"""

ENV = """COMPOSE_PROFILES=chrome,desktop
DESKTOP_VM_TOKEN=secret-one
DESKTOP_OPERATOR_TOKEN=secret-two
RSCHED_DESKTOP_MEM_MB=2560
RSCHED_HOME={home}
BROWSER_CDP_TOKEN=keep-me
"""


def _stub(path: Path, name: str, body: str) -> None:
    exe = path / name
    exe.write_text("#!/usr/bin/env bash\n" + body + "\n")
    exe.chmod(0o755)


@pytest.fixture
def host(tmp_path: Path) -> dict:
    """A checkout, a data dir with two old home disks, and stub host tools on PATH."""
    repo = tmp_path / "checkout"
    (repo / "deploy" / "machine" / "apparmor").mkdir(parents=True)
    shutil.copy(SCRIPT, repo / "deploy" / "machine" / SCRIPT.name)
    shutil.copy(TRANSFORM, repo / "deploy" / "machine" / TRANSFORM.name)
    (repo / "deploy" / "machine" / "entrypoint.sh").write_text("#!/bin/sh\n")
    (repo / "deploy" / "machine" / "apparmor" / "rsched-machine").write_text("# profile\n")

    data = tmp_path / "data"
    homes = data / "desktop-vm" / "homes"
    homes.mkdir(parents=True)
    (homes / "routines--news.img").write_text("disk one")
    (homes / "conversations--chat.img").write_text("disk two")
    (repo / ".env").write_text(ENV.format(home=data))
    (repo / "docker-compose.override.yml").write_text(OVERRIDE)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls.log"
    _stub(bin_dir, "docker", f'echo "docker $*" >> {calls}\n'
          'case "$*" in\n'
          '  "ps -a --format {{.Names}}") echo rsched-desktop ;;\n'
          '  "ps --format {{.Names}}") echo rsched ;;\n'
          f'  *"rsched drain --holder"*) exit "$(cat {tmp_path}/drain-exit 2>/dev/null || echo 0)" ;;\n'
          '  "compose version"*) echo v2.30.0 ;;\n'
          '  "logs rsched-machine") echo "[machine] listening; the machine is off" ;;\n'
          'esac\nexit 0')
    _stub(bin_dir, "apparmor_parser", f'echo "apparmor_parser $*" >> {calls}')
    # sudo runs what follows it; install only reports, since /etc/apparmor.d is not ours here
    _stub(bin_dir, "sudo", f'echo "sudo $*" >> {calls}; [ "$1" = -v ] || exec "$@"')
    _stub(bin_dir, "install", f'echo "install $*" >> {calls}')

    # pytest's tmp filesystem is small; the real check (25 GB) is the script's default.
    env = dict(
        os.environ,
        PATH=f"{bin_dir}:{os.environ['PATH']}",
        HOME=str(data),
        RSCHED_MACHINE_MIN_FREE_GB="1",
        RSCHED_KVM_DEVICE=str(tmp_path / "kvm"),    # the engine's container, where this runs, has none
    )
    (tmp_path / "kvm").touch()
    return {"repo": repo, "data": data, "env": env, "calls": calls}


def _run(host: dict, *args: str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(host["repo"] / "deploy" / "machine" / SCRIPT.name), *args],
        check=False, capture_output=True, text=True, env=host["env"] | env, cwd=str(host["data"]),
    )


def test_the_dry_run_changes_nothing_on_the_host(host: dict) -> None:
    before = {p: p.read_bytes() for p in host["repo"].rglob("*") if p.is_file()}
    disks = sorted(p.name for p in (host["data"] / "desktop-vm" / "homes").iterdir())

    proc = _run(host)

    assert proc.returncode == 0, proc.stderr
    assert "DRY RUN" in proc.stdout
    assert "WOULD" in proc.stdout
    assert "stopped and removed" not in proc.stdout     # it claims nothing it did not do
    assert "machine/homes/routines--news.img" in proc.stdout
    assert ",machine/" not in proc.stdout               # nor a second way of doing one step
    assert {p: p.read_bytes() for p in host["repo"].rglob("*") if p.is_file()} == before
    assert sorted(p.name for p in (host["data"] / "desktop-vm" / "homes").iterdir()) == disks
    assert not host["calls"].exists() or "stop" not in host["calls"].read_text()


def test_the_override_diff_is_written_where_tmpdir_says(host: dict) -> None:
    """The two files the override diff is made from are temporary files, so they go to TMPDIR: a
    run's commands are given a scratch folder of their own and /tmp is closed to them, and a
    script that writes /tmp by name cannot run inside one at all."""
    scratch = Path(host["env"]["HOME"]) / "scratch"
    scratch.mkdir()

    proc = _run(host, TMPDIR=str(scratch))

    assert proc.returncode == 0, proc.stdout + proc.stderr
    made = sorted(p.name.rsplit(".", 1)[0] for p in scratch.iterdir())
    assert made == ["rsched-override-after", "rsched-override-before"], sorted(scratch.iterdir())


def test_apply_moves_the_disks_and_rewrites_both_files(host: dict) -> None:
    proc = _run(host, "--apply")
    assert proc.returncode == 0, proc.stdout + proc.stderr

    moved = sorted(p.name for p in (host["data"] / "machine" / "homes").iterdir())
    assert moved == ["conversations--chat.img", "routines--news.img"]
    assert (host["data"] / "machine" / "homes" / "routines--news.img").read_text() == "disk one"

    env = (host["repo"] / ".env").read_text()
    assert "DESKTOP_VM_TOKEN" not in env and "RSCHED_DESKTOP_MEM_MB" not in env
    assert "BROWSER_CDP_TOKEN=keep-me" in env
    assert "machine" in env.split("COMPOSE_PROFILES=")[1].split("\n")[0]
    assert "desktop" not in env.split("COMPOSE_PROFILES=")[1].split("\n")[0]

    override = (host["repo"] / "docker-compose.override.yml").read_text()
    assert "  machine:" in override and "  desktop:" not in override
    assert "/dev/kvm" not in override
    assert "volumes: *workspaces" in override

    calls = host["calls"].read_text()
    assert "docker stop -t 45 rsched-desktop" in calls
    assert "docker compose build machine" in calls
    assert "apparmor_parser -r" in calls
    order = [calls.index(step) for step in (
        "sudo -v", "rsched drain --holder", "docker stop", "docker compose up -d",
        "rsched drain --resume --holder", "rsched postdeploy")]
    assert order == sorted(order)

    backups = list(host["repo"].glob(".env.pre-machine.*"))
    assert backups and "DESKTOP_VM_TOKEN" in backups[0].read_text()


def test_running_it_twice_is_a_no_op(host: dict) -> None:
    assert _run(host, "--apply").returncode == 0
    env_once = (host["repo"] / ".env").read_text()
    override_once = (host["repo"] / "docker-compose.override.yml").read_text()

    second = _run(host, "--apply")

    assert second.returncode == 0, second.stdout + second.stderr
    assert (host["repo"] / ".env").read_text() == env_once
    assert (host["repo"] / "docker-compose.override.yml").read_text() == override_once
    assert "already" in second.stdout


def test_a_run_still_working_stops_it_before_anything_is_torn_down(host: dict, tmp_path) -> None:
    """Recreating the engine's container would end that run, so the script changes nothing, and
    says that scheduling is paused and how to lift it.
    """
    (tmp_path / "drain-exit").write_text("1")
    proc = _run(host, "--apply")
    assert proc.returncode == 1
    assert "nothing was changed" in proc.stderr
    assert "still PAUSED" in proc.stderr and "drain --resume --holder" in proc.stderr
    assert "docker stop" not in host["calls"].read_text()
    assert "DESKTOP_VM_TOKEN" in (host["repo"] / ".env").read_text()


def test_it_refuses_a_host_that_cannot_run_the_machine(host: dict, tmp_path: Path) -> None:
    """Without apparmor_parser the container would never start, so the script stops first."""
    (tmp_path / "bin" / "apparmor_parser").unlink()

    proc = _run(host, "--apply")

    assert proc.returncode == 1
    assert "apparmor_parser" in proc.stderr
    assert (host["repo"] / ".env").read_text().count("DESKTOP_VM_TOKEN") == 1


def test_it_refuses_a_host_without_kvm(host: dict, tmp_path: Path) -> None:
    (tmp_path / "kvm").unlink()
    proc = _run(host, "--apply")
    assert proc.returncode == 1 and "cannot run the machine" in proc.stderr
    assert not host["calls"].exists()


def test_the_transform_leaves_an_already_migrated_override_alone() -> None:
    proc = subprocess.run(
        ["python3", str(TRANSFORM), "--selftest"], check=False, capture_output=True, text=True
    )
    assert proc.returncode == 0, proc.stderr
    assert "selftest ok" in proc.stdout


def test_a_profile_list_that_only_root_may_read_does_not_stop_the_move(host, tmp_path):
    """The kernel's list looks readable to everybody and is not. A folder is like that for `cat`."""
    done = _run(host, "--apply", RSCHED_APPARMOR_LIST=str(tmp_path))
    assert done.returncode == 0, done.stdout + done.stderr
    assert "accepted the profile" in done.stdout


def test_a_profile_the_kernel_does_not_list_stops_the_move(host, tmp_path):
    listed = tmp_path / "profiles"
    listed.write_text("docker-default (enforce)\n")
    done = _run(host, "--apply", RSCHED_APPARMOR_LIST=str(listed))
    assert done.returncode != 0 and "did not load" in done.stderr


def test_the_script_waits_for_the_words_the_broker_says():
    """Another wording would cost two minutes of waiting for what had already happened."""
    broker = (REPO / "deploy" / "machine" / "broker" / "__main__.py").read_text()
    assert 'log.info("listening; ' in broker
    assert r"grep -q '\[machine\] listening'" in SCRIPT.read_text()
