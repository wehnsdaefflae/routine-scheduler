"""What the guest's image holds besides Python (deploy/machine/guest/{session,system}), read as text."""

from __future__ import annotations

import configparser
import json
import os
import re
import subprocess
from pathlib import Path

GUEST = Path(__file__).resolve().parents[2] / "deploy" / "machine" / "guest"
SESSION = (GUEST / "session" / "session.sh").read_text(encoding="utf-8")


def _unit(name: str) -> configparser.ConfigParser:
    unit = configparser.ConfigParser(strict=False, interpolation=None)
    unit.read_string((GUEST / "system" / name).read_text(encoding="utf-8"))
    return unit


def test_a_screen_can_be_reached_through_no_network_socket():
    """All screens share one network link, and a VNC server without a password lies on it."""
    server = " ".join(re.search(r"^ *Xvnc .*?&$", SESSION, re.MULTILINE | re.DOTALL)[0].split())
    for flag in ("-rfbport -1", '-rfbunixpath "$DESKTOP_VNC_SOCKET"', "-rfbunixmode 0600",
                 "-nolisten tcp", "-nolisten local", '-auth "$XAUTHORITY"'):
        assert flag in server, flag
    assert "-SecurityTypes None" in server


def test_the_session_scripts_are_sound_and_can_be_started():
    for name in ("session.sh", "inner.sh"):
        script = GUEST / "session" / name
        assert os.access(script, os.X_OK), name
        assert subprocess.run(["bash", "-n", str(script)], check=False).returncode == 0


def test_the_supervisor_owns_its_control_groups_and_starts_after_the_boot_step():
    unit = _unit("machine-supervisor.service")
    service = unit["Service"]
    assert service["Delegate"] == "yes" and service["DelegateSubgroup"] == "supervisor"
    assert service["ExecStart"].endswith("-m machine.guest.supervisor")
    assert service["Environment"] == "PYTHONPATH=/usr/local/lib/rsched-machine"
    assert "machine-boot.service" in unit["Unit"]["Requires"]
    assert "machine-boot.service" in unit["Unit"]["After"]
    boot = _unit("machine-boot.service")["Service"]
    assert boot["Type"] == "oneshot" and boot["RemainAfterExit"] == "yes"


def test_a_supervisor_that_fails_takes_the_machine_down_with_it():
    """A new one would know no user; a machine that is gone, the broker replaces by a clean one."""
    unit = _unit("machine-supervisor.service")
    assert unit["Service"]["Restart"] == "no"
    assert unit["Unit"]["FailureAction"] == "poweroff-force"


def test_the_browser_policy_is_valid_and_the_skeleton_holds_the_screens_settings():
    policies = json.loads((GUEST / "system" / "firefox-policies.json").read_text(encoding="utf-8"))
    assert policies["policies"]
    assert list((GUEST / "skel").rglob("*.xml"))
