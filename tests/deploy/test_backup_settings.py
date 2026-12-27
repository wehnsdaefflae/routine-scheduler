"""Where a host's backups go is one untracked file, `deploy/backup.instance`, which the unit, the
script and the backup watch read alike; what it leaves out is said, and fails the night."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from backup_builders import share_root, snapshots
from deploy_state_builders import DEPLOY, REPO, instance_home, script_env
from helpers import write_executable
from rsched.readmodels import backup_state

UNIT = DEPLOY / "rsched-backup.service"
EXAMPLE = DEPLOY / "backup.instance.example"
#: An instance's five settings, in invented names.
VALUES = {"RSCHED_BACKUP_LOCAL": "/mnt/disk-a/rsched-backup",
          "RSCHED_MIRROR": "/mnt/share-a/rsched-backup",
          "RSCHED_MIRROR_SSH": "backup@192.0.2.7",
          "RSCHED_MIRROR_SSH_ROOT": "/volume2/Shared/rsched-backup",
          "RSCHED_MIRROR_SSH_KEY": "/home/alice/.ssh/id_a"}
PRINT = 'for n in "$@"; do if [ -n "${!n+set}" ]; then printf "%s=%s\\n" "$n" "${!n}"; fi; done'


def _filled(values: dict[str, str]) -> str:
    """The example as its own text says to fill it: the `#` off each line used, the value put in."""
    text = EXAMPLE.read_text(encoding="utf-8")
    for name, value in values.items():
        text, count = re.subn(rf"^#{name}=.*$", f"{name}={value}", text, flags=re.MULTILINE)
        assert count == 1, name
    return text


def _read(settings: Path, **env: str) -> subprocess.CompletedProcess:
    """What the script's own reader makes of the file, one `NAME=value` line per setting it set."""
    script = (f'DEPLOY_DIR="{DEPLOY}"; . "{DEPLOY}/backup/settings.sh"; '
              f'read_backup_settings || exit 78; {PRINT}')
    return subprocess.run(["bash", "-euc", script, "bash", *VALUES], capture_output=True, text=True,
                          timeout=30, check=False,
                          env={"PATH": os.environ["PATH"], "HOME": "/nowhere",
                               "RSCHED_BACKUP_SETTINGS_FILE": str(settings), **env})


def _as_systemd(text: str) -> dict[str, str]:
    """An EnvironmentFile= of plain values: a line opening with `#` or `;` is none, and nothing in a
    value is expanded."""
    return dict(line.split("=", 1) for line in text.splitlines() if line and line[0] not in "#;")


def test_the_unit_takes_every_target_from_the_instances_file_and_names_none():
    unit = UNIT.read_text(encoding="utf-8").splitlines()
    assert "EnvironmentFile=-%h/git-repos/routine-scheduler/deploy/backup.instance" in unit
    assert not [line for line in unit if line.startswith("Environment=")]
    ignored = subprocess.run(["git", "check-ignore", "-q", "deploy/backup.instance"], cwd=REPO, check=False)
    assert ignored.returncode == 0


def test_the_unit_the_script_and_the_watch_read_one_file_alike(tmp_path):
    settings = tmp_path / "backup.instance"
    settings.write_text(_filled(VALUES), encoding="utf-8")
    assert _as_systemd(settings.read_text(encoding="utf-8")) == VALUES
    read = _read(settings)
    assert read.returncode == 0, read.stderr
    assert dict(line.split("=", 1) for line in read.stdout.splitlines()) == VALUES
    assert backup_state.backup_tiers({"RSCHED_BACKUP_SETTINGS_FILE": str(settings)}) == [
        ("local", Path(VALUES["RSCHED_BACKUP_LOCAL"])), ("off-box", Path(VALUES["RSCHED_MIRROR"]))]


def test_the_example_itself_sets_nothing():
    assert _as_systemd(EXAMPLE.read_text(encoding="utf-8")) == {}
    assert _read(EXAMPLE).stdout == ""


def test_the_environment_wins_even_with_an_empty_value(tmp_path):
    settings = tmp_path / "backup.instance"
    settings.write_text(_filled(VALUES), encoding="utf-8")
    out = _read(settings, RSCHED_MIRROR="", RSCHED_BACKUP_LOCAL="/other").stdout.splitlines()
    assert "RSCHED_MIRROR=" in out and "RSCHED_BACKUP_LOCAL=/other" in out


@pytest.mark.parametrize("line", [
    "RSCHED_MIROR=/mnt/x", "RSCHED_MIRROR", "export RSCHED_MIRROR=/mnt/x", 'RSCHED_MIRROR="/mnt/x"',
    "RSCHED_MIRROR=/mnt/x # the NAS", "RSCHED_MIRROR_SSH_KEY=~/.ssh/id_a",
    "RSCHED_BACKUP_LOCAL=$HOME/b", "; a comment"])
def test_a_line_its_readers_could_take_differently_is_refused(tmp_path, line):
    settings = tmp_path / "backup.instance"
    settings.write_text(line + "\n", encoding="utf-8")
    proc = _read(settings)
    assert proc.returncode == 78
    assert proc.stdout == "" and "backup.instance" in proc.stderr


def test_a_named_file_that_is_missing_is_refused(tmp_path):
    proc = _read(tmp_path / "gone")
    assert proc.returncode == 78 and "cannot read" in proc.stderr


# ---- a night with settings missing ------------------------------------------------------------


@pytest.fixture
def local(tmp_path) -> Iterator[Path]:
    with share_root(tmp_path) as root:
        yield root


def _night(tmp_path: Path, settings: str, *args: str, **env: str):
    """One run as the unit starts it, with the instance's file as its only word on the targets, and
    the attempts it logged."""
    home = instance_home(tmp_path)
    file, log = tmp_path / "backup.instance", tmp_path / "attempts.jsonl"
    file.write_text(settings, encoding="utf-8")
    proc = subprocess.run(["bash", str(DEPLOY / "backup.sh"), *(args or ("",))], capture_output=True,
                          text=True, timeout=120, check=False,
                          env={**script_env(home), "RSCHED_BACKUP_SETTINGS_FILE": str(file),
                               "BACKUP_LOCK": str(tmp_path / "backup.lock"),
                               "BACKUP_ATTEMPTS_FILE": str(log), "GC_REPOS": "0", **env})
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    return proc, [(row["tier"], row["outcome"]) for row in rows], file


def test_without_a_local_target_no_snapshot_is_taken_and_the_unit_fails(tmp_path):
    proc, outcomes, file = _night(tmp_path, "")
    assert proc.returncode == 78
    assert "took NO snapshot" in proc.stderr and "RSCHED_BACKUP_LOCAL" in proc.stderr
    assert str(file) in proc.stderr
    assert outcomes == [("local", "refused")]


def test_an_offbox_tier_nobody_configured_fails_the_night_after_its_local_snapshot(tmp_path, local):
    """Losing the file or misplacing the line would otherwise drop the copy that survives losing
    this box, and every night would still read as a good one."""
    proc, outcomes, file = _night(tmp_path, f"RSCHED_BACKUP_LOCAL={local}\n")
    assert proc.returncode == 78
    assert len(snapshots(local)) == 1 and (local / ".rsched-backup-completed").is_file()
    assert "NO OFF-BOX TARGET" in proc.stderr and str(file) in proc.stderr
    assert outcomes == [("local", "complete"), ("offbox", "refused")]


@pytest.mark.parametrize(("settings", "env", "said"), [
    ("RSCHED_MIRROR=\n", {}, "off-box mirror: not configured"),
    ("", {"SKIP_OFFBOX": "1"}, "off-box mirror: skipped")])
def test_a_local_tier_alone_is_a_good_night_when_someone_said_so(tmp_path, local, settings, env, said):
    proc, outcomes, _ = _night(tmp_path, f"RSCHED_BACKUP_LOCAL={local}\n{settings}", **env)
    assert proc.returncode == 0, proc.stderr
    assert said in proc.stdout
    assert outcomes == [("local", "complete")]


def test_both_tiers_run_from_the_file_alone(tmp_path, local):
    offbox = local.parent / "offbox" / "rsched-backup"
    proc, outcomes, _ = _night(tmp_path, f"RSCHED_BACKUP_LOCAL={local}\nRSCHED_MIRROR={offbox}\n")
    assert proc.returncode == 0, proc.stderr
    assert snapshots(local) == snapshots(offbox)
    assert outcomes == [("local", "complete"), ("offbox", "complete")]


def test_the_files_ssh_settings_reach_the_offbox_step(tmp_path, local):
    """The login, the key and the far end's own spelling of the folder, as ssh is given them."""
    calls = tmp_path / "ssh-calls"
    write_executable(tmp_path / "bin" / "ssh", f'#!/bin/sh\necho "$*" >> {calls}\nexit 255\n')
    settings = _filled({**VALUES, "RSCHED_BACKUP_LOCAL": str(local)})
    proc, outcomes, _ = _night(tmp_path, settings,
                               PATH=f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    assert proc.returncode == 0, "an off-box refusal does not fail the night"
    call = calls.read_text(encoding="utf-8").splitlines()[0]
    assert f"-i {VALUES['RSCHED_MIRROR_SSH_KEY']} {VALUES['RSCHED_MIRROR_SSH']} " in call
    assert call.endswith(VALUES["RSCHED_MIRROR_SSH_ROOT"])
    assert outcomes == [("local", "complete"), ("offbox", "refused")]


@pytest.mark.parametrize("name", ["MIRROR_ROOT", "RSCHED_MIRROR"])
def test_an_offbox_folder_named_for_one_run_is_not_replaced_by_the_files_ssh_target(tmp_path, local, name):
    """The file's login leads to the file's folder, so it says nothing about another one."""
    offbox = local.parent / "elsewhere" / "rsched-backup"
    calls = tmp_path / "ssh-calls"
    write_executable(tmp_path / "bin" / "ssh", f'#!/bin/sh\necho "$*" >> {calls}\nexit 255\n')
    proc, outcomes, _ = _night(tmp_path, _filled({**VALUES, "RSCHED_BACKUP_LOCAL": str(local)}),
                               PATH=f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
                               **{name: str(offbox)})
    assert proc.returncode == 0, proc.stderr
    assert not calls.exists()
    assert snapshots(offbox) == snapshots(local)
    assert outcomes == [("local", "complete"), ("offbox", "complete")]


# ---- no tracked file names a target ------------------------------------------------------------


#: The micro-VM guests' two private links and the ranges the desktop firewall closes are the product's.
PRODUCT_NETS = ("192.168.249.", "192.168.250.", "192.168.0.0/16", "10.0.0.0/8")
DOCUMENTATION = [ipaddress.ip_network(net) for net in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]


def test_the_deploy_tree_names_no_hosts_address_and_no_persons_key():
    tracked = subprocess.run(["git", "ls-files", "-z", "deploy"], cwd=REPO, capture_output=True,
                             check=True).stdout.decode().split("\0")
    named = []
    for rel in filter(None, tracked):
        if not (REPO / rel).is_file():
            continue
        for line in (REPO / rel).read_text(encoding="utf-8").splitlines():
            named += [f"{rel}: {login}" for login in re.findall(r"\w+@(\d+(?:\.\d+){3})\b", line)
                      if not any(ipaddress.ip_address(login) in net for net in DOCUMENTATION)]
            named += [f"{rel}: {at}" for at in re.findall(r"\b(?:192\.168|10)(?:\.\d+)+(?:/\d+)?", line)
                      if at.count(".") >= 3 and not at.startswith(PRODUCT_NETS)]
            named += [f"{rel}: {key}" for key in re.findall(r"\.ssh/(id_\w+)", line)
                      if key not in ("id_example", "id_ed25519", "id_rsa")]
    assert not named
