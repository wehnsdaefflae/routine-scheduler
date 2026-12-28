"""The machine's settings as its broker reads them: `settings.json` in the control directory,
written by the daemon from config.yaml. The broker refuses every lease until the file is there, and
again once the operator's network rule cannot be read.
"""

from __future__ import annotations

from rsched.config import ServerConfig
from rsched.core.paths import atomic_write_json, read_json

from .client import control_dir

SETTINGS_FILE = "settings.json"


def document(server: ServerConfig) -> dict:
    """The file's content. `network` is null when the operator's rule cannot be read: any rule put
    in its place would be a guess about what is closed.
    """
    rule = server.machine_network
    return {"version": 1, "memory_mb": server.machine_memory_mb,
            "idle_suspend_min": server.machine_idle_suspend_min,
            "max_screens": server.machine_max_screens,
            "fresh_boot_h": server.machine_fresh_boot_h,
            "network": None if rule is None else rule.model_dump(mode="json")}


def publish(server: ServerConfig) -> bool:
    """Bring the file up to date; whether it had to be written. An instance without a machine has no
    control directory, and none is made for it.
    """
    control = control_dir()
    wanted = document(server)
    if not control.is_dir() or read_json(control / SETTINGS_FILE) == wanted:
        return False
    atomic_write_json(control / SETTINGS_FILE, wanted)
    return True
