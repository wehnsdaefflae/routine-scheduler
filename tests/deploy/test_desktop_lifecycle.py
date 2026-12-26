"""One desktop's boot and stop (deploy/desktop-broker/vms.py) with the hypervisor's tools replaced:
what a failure on the way may not leave behind — a held slot, a broken home disk, a lost screen."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "deploy" / "desktop-broker"))

import vms  # noqa: E402

NAME = "routines--alpha"


@pytest.fixture
def fleet(tmp_path):
    return vms.Fleet(vms.Settings(state=tmp_path, max_vms=1, home_gb=1))


class Hypervisor:
    """A VMM process that ignores its power button and ends only when killed."""

    def __init__(self) -> None:
        self.killed = False

    def poll(self) -> int | None:
        return -9 if self.killed else None

    def wait(self, timeout: float) -> int:
        if not self.killed:
            raise subprocess.TimeoutExpired("cloud-hypervisor", timeout)
        return -9

    def kill(self) -> None:
        self.killed = True


def _running(fleet) -> tuple[vms.VM, Hypervisor]:
    vmm = Hypervisor()
    vm = vms.VM(name=NAME, slot=0, dir=fleet.s.state / "run" / NAME)
    vm.dir.mkdir(parents=True)
    vm.proc = vmm
    vm.ready.set()
    fleet.vms[NAME] = vm
    return vm, vmm


def test_a_hypervisor_that_does_not_answer_is_killed_and_gives_its_slot_back(fleet, monkeypatch):
    """The power button is pressed through the VMM's own socket, so a wedged VMM hangs that
    command too. Its slot would otherwise stay held until the container restarts."""
    _, vmm = _running(fleet)

    def hangs(argv, *, timeout, **_kwargs):
        raise subprocess.TimeoutExpired(argv, timeout)

    monkeypatch.setattr(vms.subprocess, "run", hangs)
    assert fleet.stop(NAME, "test")
    assert vmm.killed
    assert fleet.vms == {} and fleet._free_slot() == 0


def test_a_console_log_that_cannot_be_kept_does_not_hold_the_slot(fleet, monkeypatch):
    """The log is copied out for a person to read later; a full disk loses the copy, never the
    slot."""
    vm, _ = _running(fleet)
    (vm.dir / "serial.log").write_text("boot")

    def full(_src, _dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(vms.shutil, "copyfile", full)
    monkeypatch.setattr(vms.subprocess, "run", lambda *_a, **_k: None)
    assert fleet.stop(NAME, "test")
    assert fleet.vms == {} and not vm.dir.exists()


def test_a_home_disk_exists_only_once_its_filesystem_does(fleet, monkeypatch):
    """The disk is kept for good and made only when it is missing, so a half-made one would be
    booted for ever after and never mount."""
    def run(argv, **_kwargs):
        if argv[0] == "mkfs.ext4":
            raise subprocess.CalledProcessError(1, argv)

    monkeypatch.setattr(vms.subprocess, "run", run)
    vm = vms.VM(name=NAME, slot=0, dir=fleet.s.state / "run" / NAME)
    fleet._boot(vm)
    assert vm.ready.is_set() and "CalledProcessError" in vm.failed
    home = fleet.s.state / "homes" / f"{NAME}.img"
    assert not home.exists()

    monkeypatch.setattr(vms.subprocess, "run", lambda *_a, **_k: None)
    monkeypatch.setattr(vms.subprocess, "Popen", lambda *_a, **_k: Hypervisor())
    monkeypatch.setattr(vms, "agent_call", lambda *_a, **_k: {"ok": True})
    again = vms.VM(name=NAME, slot=0, dir=vm.dir)
    fleet._boot(again)
    assert again.failed == "" and home.stat().st_size == 2**30


def test_a_boot_still_making_the_home_disk_never_writes_into_the_next_boots(fleet, monkeypatch):
    """A desktop stopped while its disk is being made leaves that boot running, and the next one
    may make the same disk. Two writers in one file would leave a filesystem that is neither's."""
    run_dir = fleet.s.state / "run" / NAME
    later = vms.VM(name=NAME, slot=0, dir=run_dir)
    writers = iter((b"stopped", b"current"))

    def run(argv, **_kwargs):
        if argv[0] != "mkfs.ext4":
            return
        mine = next(writers)
        with Path(argv[-1]).open("r+b") as disk:
            if mine == b"stopped":
                fleet._boot(later)
            disk.write(mine)

    monkeypatch.setattr(vms.subprocess, "run", run)
    monkeypatch.setattr(vms.subprocess, "Popen", lambda *_a, **_k: Hypervisor())
    monkeypatch.setattr(vms, "agent_call", lambda *_a, **_k: {"ok": True})
    fleet._boot(vms.VM(name=NAME, slot=0, dir=run_dir))
    assert later.failed == ""
    with (fleet.s.state / "homes" / f"{NAME}.img").open("rb") as disk:
        assert disk.read(7) == b"current"


def test_a_boot_writes_the_screen_tokens_under_the_fleets_lock(fleet, monkeypatch):
    """Every writer goes through one temporary file. Two at once would move it away from under
    each other, and the boot that lost would be reported as failed."""
    held: list[bool] = []
    monkeypatch.setattr(vms.subprocess, "run", lambda *_a, **_k: None)
    monkeypatch.setattr(vms.subprocess, "Popen", lambda *_a, **_k: SimpleNamespace(poll=lambda: None))
    monkeypatch.setattr(vms, "agent_call", lambda *_a, **_k: {"ok": True})
    monkeypatch.setattr(fleet, "_write_tokens", lambda: held.append(fleet.lock.locked()))
    vm = vms.VM(name=NAME, slot=0, dir=fleet.s.state / "run" / NAME)
    fleet._boot(vm)
    assert vm.failed == "" and held == [True]
