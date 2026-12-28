"""The one Cloud Hypervisor process: booted from the image or restored from a snapshot, given and
relieved of disks and folder devices while it runs, and ended.

The system disk is an overlay on the image's read-only base, made new for every clean boot, so a
boot is always the image's system. The overlay outlives a suspend, because the saved memory
belongs to exactly that disk.
"""

from __future__ import annotations

import contextlib
import json
import logging
import shutil
import subprocess
import time
from pathlib import Path

from . import links
from .config import Environment

log = logging.getLogger("machine.broker")

#: How long the guest gets to shut down after its power button, before the process is killed.
STOP_GRACE_S = 25
#: Between a run (1000) and the scheduler's daemon (0): under memory pressure the kernel takes a run
#: first, and the machine with everybody in it before the daemon.
OOM_SCORE_ADJ = 500
_SNAPSHOT_TIMEOUT_S = 180
_COMMAND_TIMEOUT_S = 30
_DETACH_WAIT_S = 10


class HypervisorError(Exception):
    """The hypervisor did not do what it was told, with its own words."""


class Hypervisor:
    """The process and its API socket. `directory` keeps the overlay and the logs, `sockets` what
    exists only while it runs.
    """

    def __init__(self, env: Environment) -> None:
        self.env = env
        self.directory = env.state / "vm"
        self.sockets = env.state / "run"
        self.proc: subprocess.Popen | None = None

    @property
    def vsock(self) -> Path:
        return self.sockets / "vsock.sock"

    @property
    def _api(self) -> Path:
        return self.sockets / "api.sock"

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def boot(self, memory_mb: int) -> None:
        """Start a clean system; it is up only when the supervisor answers."""
        shutil.rmtree(self.directory, ignore_errors=True)
        self.directory.mkdir(parents=True, mode=0o700)
        image, overlay = self.env.image, self.directory / "root.qcow2"
        _run(["qemu-img", "create", "-q", "-f", "qcow2", "-F", "raw", "-b",
              str(image / "root.img"), str(overlay), f"{self.env.root_gb}G"], 60)
        self._launch([
            "--kernel", str(image / "vmlinuz"), "--initramfs", str(image / "initrd.img"),
            "--cmdline", kernel_words(self.env.tz),
            "--disk", f"path={overlay},image_type=qcow2,backing_files=on",
            "--cpus", f"boot={self.env.cpus}",
            # shared: the file daemons map guest memory, which rules out merging equal pages.
            "--memory", f"size={memory_mb}M,shared=on",
            "--net", *(f"tap={link.tap},mac={link.mac}" for link in links.LINKS),
            "--vsock", f"cid=3,socket={self.vsock}",
            "--rng", "src=/dev/urandom",
            "--serial", f"file={self.directory / 'serial.log'}", "--console", "off"])

    def restore(self, snapshot: Path) -> None:
        """Start from `snapshot`, and let the guest run on."""
        self._launch(["--restore", f"source_url=file://{snapshot}"])
        deadline = time.monotonic() + _COMMAND_TIMEOUT_S
        while not self._api.exists():
            if not self.alive() or time.monotonic() > deadline:
                raise HypervisorError(f"the restored machine did not start\n{self.log_tail()}")
            time.sleep(0.05)
        self._tell("resume", timeout=_SNAPSHOT_TIMEOUT_S)

    def save(self, snapshot: Path) -> None:
        """Pause the guest, write it to the empty directory `snapshot`, and end the process."""
        self._tell("pause")
        self._tell("snapshot", f"file://{snapshot}", timeout=_SNAPSHOT_TIMEOUT_S)
        self.kill()

    def attach_disk(self, name: str, image: Path) -> None:
        """Plug a raw disk in; the guest finds it by `name`, its serial number."""
        self._tell("add-disk", f"path={image},image_type=raw,id={name},serial={name}")

    def attach_folder(self, tag: str, sock: Path) -> None:
        """Plug the folder served at `sock` in, under `tag`."""
        self._tell("add-fs", f"tag={tag},socket={sock},id={tag}")

    def detach(self, name: str) -> None:
        """Unplug a device, and return once it is gone: only then may what is behind it end."""
        self._tell("remove-device", name)
        deadline = time.monotonic() + _DETACH_WAIT_S
        while name in self._devices():
            if time.monotonic() > deadline:
                raise HypervisorError(f"the guest did not let go of the device {name}")
            time.sleep(0.05)

    def _devices(self) -> dict:
        """The devices by their ids, those still being unplugged among them."""
        try:
            tree = json.loads(self._tell("info"))["device_tree"]
        except (ValueError, KeyError, TypeError) as exc:
            raise HypervisorError(f"the list of devices cannot be read: {exc}") from None
        if not isinstance(tree, dict):
            raise HypervisorError("the list of devices cannot be read")
        return tree

    def power_off(self) -> None:
        """Press the power button and wait for a clean shutdown; kill it after the grace."""
        if self.proc is None:
            return
        if self.alive():
            with contextlib.suppress(HypervisorError):
                self._tell("power-button", timeout=10)
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(STOP_GRACE_S)
        self.kill()

    def kill(self) -> None:
        """End the process at once, whatever state it is in, and take its sockets away."""
        if self.proc is not None:
            if self.alive():
                self.proc.kill()
            self.proc.wait()
            self.proc = None
        self._api.unlink(missing_ok=True)
        self.vsock.unlink(missing_ok=True)

    def log_tail(self, lines: int = 15) -> str:
        """The end of the hypervisor's log and of the guest's console: what a failed start says."""
        out = []
        for name in ("vmm.log", "serial.log"):
            with contextlib.suppress(OSError):
                text = (self.directory / name).read_text(encoding="utf-8", errors="replace")
                out += [f"[{name}] {line}" for line in text.splitlines()[-lines:]]
        return "\n".join(out)

    def _launch(self, argv: list[str]) -> None:
        self.kill()
        self.sockets.mkdir(parents=True, exist_ok=True)
        try:
            # `vmm` rather than `log`: the module's logger is named `log`, and shadowing it
            # here once cost a boot its exception handler.
            with (self.directory / "vmm.log").open("ab") as vmm:
                self.proc = subprocess.Popen(
                    ["cloud-hypervisor", "--api-socket", f"path={self._api}", *argv],
                    stdin=subprocess.DEVNULL, stdout=vmm, stderr=vmm, start_new_session=True)
        except FileNotFoundError as exc:
            raise HypervisorError(f"the hypervisor did not start: {exc}") from None
        try:
            Path(f"/proc/{self.proc.pid}/oom_score_adj").write_text(f"{OOM_SCORE_ADJ}\n",
                                                                    encoding="ascii")
        except OSError as exc:
            # The rank is an optimisation — it only says WHOSE processes the kernel takes first
            # under memory pressure. Where `/proc` cannot be written (a sandbox that does not
            # grant it, a restricted container) the machine still boots, and the only loss is
            # that it is no likelier a victim than the daemon.
            log.warning("the machine's out-of-memory rank was left at the default: %s", exc)

    def _tell(self, command: str, *args: str, timeout: float = _COMMAND_TIMEOUT_S) -> str:
        return _run(["ch-remote", "--api-socket", str(self._api), command, *args], timeout)


def _run(argv: list[str], timeout: float) -> str:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HypervisorError(str(exc)) from None
    if done.returncode:
        said = (done.stderr or done.stdout).strip()[-500:]
        raise HypervisorError(f"{argv[0]} {argv[3] if len(argv) > 3 else ''} failed: {said}")
    return done.stdout


def kernel_words(tz: str) -> str:
    """The kernel command line. `init_on_free` empties freed memory, so a snapshot holds no secret
    of a command that ended.
    """
    words = ["console=ttyS0", "root=/dev/vda", "rw", "net.ifnames=0", "quiet", "init_on_free=1",
             f"rsched.commands={links.COMMANDS.guest}/30,{links.COMMANDS.gateway}",
             f"rsched.screens={links.SCREENS.guest}/30,{links.SCREENS.gateway}"]
    return " ".join([*words, *([f"rsched.tz={tz}"] if tz else [])])
