"""The engine's Python environment as the machine sees it: this container's own copy, brought to the
checkout's lock file, which the engine follows at each of its starts. A command in the machine
therefore never runs on other packages than the engine that sent it.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

from .wire import RefusalError

_SOURCES = ("uv.lock", "pyproject.toml")
_SYNC_TIMEOUT_S = 900


def _uv_sync(checkout: Path, venv: Path) -> None:
    done = subprocess.run(["uv", "sync", "--frozen", "--inexact", "--project", str(checkout)],
                          env={**os.environ, "UV_PROJECT_ENVIRONMENT": str(venv)},
                          capture_output=True, text=True, timeout=_SYNC_TIMEOUT_S, check=False)
    if done.returncode:
        raise OSError(done.stderr.strip()[-500:])


class EngineEnv:
    """The copy at `venv` and the digest of the lock file it was made from."""

    def __init__(self, checkout: Path, venv: Path,
                 sync: Callable[[Path, Path], None] = _uv_sync) -> None:
        self._checkout = checkout
        self._venv = venv
        self._stamp = venv / ".machine-lock"
        self._sync = sync
        self._lock = threading.Lock()

    def _digest(self) -> str:
        digest = hashlib.sha256()
        for name in _SOURCES:
            digest.update((self._checkout / name).read_bytes())
        return digest.hexdigest()

    def refresh(self, in_use: Callable[[], bool]) -> None:
        """Return with the copy at the lock file. `busy` when it would have to change under somebody
        logged in; `refused` when it cannot be made.
        """
        with self._lock:
            try:
                wanted = self._digest()
                if self._stamp.is_file() and self._stamp.read_text(encoding="ascii") == wanted:
                    return
                if in_use():
                    raise RefusalError("busy", "the scheduler's Python packages changed, and the "
                                       "machine's copy cannot follow while other users are logged "
                                       "in")
                self._stamp.unlink(missing_ok=True)
                self._sync(self._checkout, self._venv)
                self._stamp.write_text(wanted, encoding="ascii")
            except (OSError, subprocess.SubprocessError) as exc:
                raise RefusalError("refused", "the machine's copy of the scheduler's Python "
                                              f"packages could not be made: {exc}") from None
