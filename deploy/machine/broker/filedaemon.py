"""The file daemon behind one user's folders. It runs as the operator and serves the user's staged
tree, showing the operator's files as the user's own and writing the user's as the operator's.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

from .wire import RefusalError

PROGRAM = "/usr/libexec/virtiofsd"
_SOCKET_WAIT_S = 10


def arguments(stage: Path, sock: Path, uid: int, owner: tuple[int, int]) -> list[str]:
    """The daemon's command line for the guest's `uid` and the operator's (uid, gid) `owner`."""
    return [PROGRAM, "--shared-dir", str(stage), "--socket-path", str(sock),
            "--sandbox", "none", "--cache", "auto", "--announce-submounts",
            "--translate-uid", f"map:{uid}:{owner[0]}:1",
            "--translate-gid", f"map:{uid}:{owner[1]}:1"]


class FileDaemon:
    """One running daemon; it ends by itself when the guest's side of its socket goes."""

    def __init__(self, stage: Path, sock: Path, log: Path, uid: int) -> None:
        """Start it and wait until it can be plugged in; `refused` when it does not come up."""
        self.sock = sock
        sock.unlink(missing_ok=True)
        argv = arguments(stage, sock, uid, (os.getuid(), os.getgid()))
        with log.open("ab") as out:
            # umask 0: the guest's kernel has applied the command's own to every mode it sends
            self._proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                                          start_new_session=True, umask=0)
        deadline = time.monotonic() + _SOCKET_WAIT_S
        while not sock.exists():
            if self._proc.poll() is not None or time.monotonic() > deadline:
                self.stop()
                raise RefusalError("refused", f"the file daemon did not start (see {log})")
            time.sleep(0.02)

    def stop(self) -> None:
        """End it. While its device is still plugged in, this hangs the guest's readers."""
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        self._proc.wait()
        self.sock.unlink(missing_ok=True)
