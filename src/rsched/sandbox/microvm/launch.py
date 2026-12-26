"""The HOST side of one micro-VM util call: start its filesystem daemons, claim its network
link, boot its guest, wait, relay what the guest wrote. Run as a script (`python launch.py
<ctl>`) by the process runner, so the call's deadline, abort and cancel end this process GROUP.
Standard library only: it starts in the call's scoped environment.

THE EXIT CODE IS THE PROTOCOL: the guest's own code once it wrote `done`; `LAUNCH_FAILED` when
it never wrote `started`, so the caller may run the call in the jail instead; 1 when the call
began and the guest stopped mid-call, which nobody may simply re-run.
"""

import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

#: The call never started in the guest; `microvm.run` may fall back to the jail.
LAUNCH_FAILED = 125
#: How long a virtiofsd gets to create its socket before the boot is abandoned.
SOCKET_WAIT_S = 10.0
#: How much of the guest's serial console a failure carries back.
CONSOLE_TAIL = 1500
#: The taps' /24 (deploy/microvm/net-setup.sh): slot i's guest is .4i+2 behind gateway .4i+1,
#: which also forwards its DNS.
NET_PREFIX = "192.168.250"
#: Tap locks this process holds until it exits.
_HELD: list[int] = []


def _spawn(cmd: list[str], log, fd: int) -> subprocess.Popen:
    return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log, pass_fds=(fd,))


def open_shared(real: str, flags: int = os.O_PATH) -> int | None:
    """An fd on `real`, or None when a link has taken the place of one of its components since the
    call was composed: the path the kernel gives back for the open fd is then another one.
    """
    fd = os.open(real, flags)
    if str(Path(f"/proc/self/fd/{fd}").readlink()) == real:
        return fd
    os.close(fd)
    return None


def _socket_ready(sock: Path, proc: subprocess.Popen) -> bool:
    deadline = time.monotonic() + SOCKET_WAIT_S
    while time.monotonic() < deadline:
        if sock.exists():
            return True
        if proc.poll() is not None:
            return False
        time.sleep(0.02)
    return False


def _daemons(ctl: Path, spec: dict, log) -> tuple[list[subprocess.Popen], list[str], str]:
    """Start one virtiofsd per share and claim a tap when the call has a network; the hypervisor
    arguments that attach them; and "" — or why the guest cannot boot.
    """
    procs: list[subprocess.Popen] = []
    fs_args: list[str] = []
    for share in spec["shares"]:
        sock = ctl / f"{share['tag']}.sock"
        try:
            fd = open_shared(share["real"])
        except OSError as exc:
            return procs, [], f"{share['dir']} cannot be shared: {exc.strerror}"
        if fd is None:
            return procs, [], f"{share['dir']} was replaced after the call was composed"
        # Named by fd: the daemon resolves its folder when it starts, and this resolves to the
        # one just checked. It opens that path again when the guest mounts it.
        proc = _spawn([spec["virtiofsd"], "--shared-dir", f"/proc/self/fd/{fd}",
                       "--socket-path", str(sock),
                       "--sandbox", "none", "--cache", "auto", "--announce-submounts",
                       *(["--readonly"] if share["ro"] else [])], log, fd)
        os.close(fd)
        procs.append(proc)
        if not _socket_ready(sock, proc):
            return procs, [], f"the file daemon for {share['dir']} did not start"
        fs_args.append(f"tag={share['tag']},socket={sock}")
    args = ["--fs", *fs_args] if fs_args else []
    if spec.get("net"):
        tap = _claim_tap(spec)
        if tap is None:
            return procs, [], "every guest network link is in use"
        slot = int(re.sub(r"\D", "", tap))   # a tap is named <prefix><slot>
        gateway = f"{NET_PREFIX}.{4 * slot + 1}"
        (ctl / "net").write_text(f"{NET_PREFIX}.{4 * slot + 2}/30 {gateway} {gateway}\n",
                                 encoding="utf-8")
        args += ["--net", f"tap={tap},mac=52:54:00:72:76:{slot:02x}"]
    return procs, args, ""


def _claim_tap(spec: dict) -> str | None:
    """Lock the first free tap for this process's lifetime — the kernel drops the lock with it,
    so a killed launcher never strands a link.
    """
    locks = Path(spec["tap_locks"])
    locks.mkdir(mode=0o700, parents=True, exist_ok=True)
    for tap in spec["taps"]:
        fd = os.open(locks / f"{tap}.lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            continue
        _HELD.append(fd)
        return tap
    return None


def _stop(procs: list[subprocess.Popen]) -> None:
    for proc in procs:
        if proc.poll() is None:
            proc.terminate()
    for proc in procs:
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()


def _relay(ctl: Path, why: str) -> int:
    """Hand the guest's two streams to this process's own, then say how the call ended."""
    for name, stream in (("stdout", sys.stdout.buffer), ("stderr", sys.stderr.buffer)):
        if (ctl / name).is_file():
            with (ctl / name).open("rb") as fh:
                shutil.copyfileobj(fh, stream)
            stream.flush()
    if (ctl / "done").is_file():
        return int((ctl / "rc").read_text(encoding="utf-8").strip() or "1")
    console = ctl / "serial.log"
    tail = console.read_text(encoding="utf-8", errors="replace")[-CONSOLE_TAIL:] \
        if console.is_file() else ""
    if not (ctl / "started").is_file():
        sys.stderr.write(f"micro-VM: the guest never started the call ({why}); its console "
                         f"ended: {tail.strip() or '(nothing)'}\n")
        return LAUNCH_FAILED
    sys.stderr.write(f"micro-VM: the guest stopped before the call finished ({why}) — its "
                     f"effects are unknown, so do not simply run it again; console: {tail}\n")
    return 1


def main(ctl: Path) -> int:
    spec = json.loads((ctl / "launch.json").read_text(encoding="utf-8"))
    with (ctl / "daemons.log").open("ab") as log:
        procs, attach, why = _daemons(ctl, spec, log)
        try:
            if not why:
                code = subprocess.call(
                    [spec["hypervisor"], "--kernel", spec["kernel"],
                     "--initramfs", spec["initramfs"], "--cmdline", spec["cmdline"],
                     "--cpus", f"boot={spec['cpus']}",
                     "--memory", f"size={spec['mem_mb']}M,shared=on",
                     "--serial", f"file={ctl / 'serial.log'}", "--console", "off", *attach],
                    stdin=subprocess.DEVNULL, stdout=log, stderr=log)
                why = f"hypervisor exit {code}"
        finally:
            _stop(procs)
    return _relay(ctl, why)


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main(Path(sys.argv[1])))
