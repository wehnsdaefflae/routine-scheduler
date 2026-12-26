"""The shared browser's VNC server admits more than one viewer. Two surfaces of the console show that
screen, and without the option the second to open would end the first; only a running container could
show it, so the option is read off the entrypoint.
"""

from __future__ import annotations

import shlex
from pathlib import Path

ENTRYPOINT = Path(__file__).resolve().parents[2] / "deploy" / "chrome-entrypoint.sh"


def test_the_browser_screen_admits_simultaneous_viewers():
    [command] = [line for line in ENTRYPOINT.read_text(encoding="utf-8").splitlines()
                 if line.startswith("x11vnc ")]
    assert "-shared" in shlex.split(command.rstrip("\\& "))
