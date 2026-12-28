"""What the broker is told: the container's environment, and the operator's settings of the
machine, which the scheduler's daemon writes to `settings.json`.

There is no default for a setting that cannot be read. Its reason is what the next lease is
refused with, because a guessed network rule opens what the operator closed.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .wire import RefusalError, fields

#: The homes whose directories are routine roots, by the name a caller uses for them.
RUN_HOMES = ("routines", "conversations", "background")
#: Where the root helper stages the folders and listens; both processes know it.
RUNTIME = Path("/run/rsched-machine")
_HOST = re.compile(r"(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
                   r"(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*")
#: A last label that makes resolvers read the whole name as an address.
_NUMBER = re.compile(r"[0-9]+|0x[0-9a-f]*")


class ConfigError(Exception):
    """The container is set up wrongly; the broker does not start."""


@dataclass(frozen=True)
class Environment:
    """The container's own part, fixed for as long as it runs."""

    home: Path
    control: Path
    state: Path
    share_roots: tuple[Path, ...]
    checkout: Path
    system_shares: tuple[Path, ...] = ()
    image: Path = Path("/opt/machine")
    engine_env: Path = Path("/opt/rsched-venv")
    runtime: Path = RUNTIME
    cpus: int = 2
    home_gb: int = 16
    root_gb: int = 12
    tz: str = ""

    @property
    def run_homes(self) -> tuple[Path, ...]:
        return tuple(self.home / name for name in RUN_HOMES)

    @classmethod
    def read(cls, env: Mapping[str, str]) -> Environment:
        """The environment `env` describes; ConfigError naming the variable that is missing or
        wrong.
        """
        def paths(name: str) -> tuple[Path, ...]:
            return tuple(Path(p) for p in env.get(name, "").split(":") if p)

        def size(name: str, default: int) -> int:
            raw = env.get(name, "")
            if raw and not (raw.isdigit() and int(raw)):
                raise ConfigError(f"{name} is {raw!r}, not a whole number above zero")
            return int(raw or default)

        for name in ("HOME", "MACHINE_SHARE_ROOTS", "MACHINE_CHECKOUT"):
            if not env.get(name):
                raise ConfigError(f"{name} is not set")
        home = Path(env["HOME"])
        try:
            tz = Path("/etc/timezone").read_text(encoding="utf-8").strip()
        except OSError:
            tz = ""
        return cls(
            home=home,
            control=Path(env.get("MACHINE_CONTROL") or home / ".local/share/rsched-vm/machine"),
            state=Path(env.get("MACHINE_STATE") or home / "machine"),
            share_roots=paths("MACHINE_SHARE_ROOTS"), checkout=Path(env["MACHINE_CHECKOUT"]),
            system_shares=paths("MACHINE_SYSTEM_SHARES"), cpus=size("MACHINE_CPUS", 2),
            home_gb=size("MACHINE_HOME_GB", 16), root_gb=size("MACHINE_ROOT_GB", 12), tz=tz)


@dataclass(frozen=True)
class NetworkRule:
    """What the commands' link may reach: `allow` only the entries, or `block` them alone."""

    mode: str
    entries: tuple[str, ...]


@dataclass(frozen=True)
class Settings:
    """The operator's settings of the machine."""

    memory_mb: int
    idle_suspend_min: int
    max_screens: int
    fresh_boot_h: int
    network: NetworkRule


def is_address(entry: str) -> bool:
    """Whether a network entry is an address or a range, not a host name."""
    try:
        ipaddress.ip_network(entry)
    except ValueError:
        return False
    return True


def is_host(entry: str) -> bool:
    """Whether a network entry is a host name that no resolver would read as an address."""
    return bool(_HOST.fullmatch(entry)) and not _NUMBER.fullmatch(entry.rpartition(".")[2])


def _rule(raw: dict | None) -> NetworkRule:
    if raw is None:
        raise ValueError("the operator's network rule cannot be read (`machine_network` in "
                         "config.yaml)")
    row = fields(raw, {"mode": str, "entries": list})
    if row["mode"] not in ("allow", "block"):
        raise ValueError(f"the network mode is {row['mode']!r}, neither allow nor block")
    for entry in row["entries"]:
        if not isinstance(entry, str) or not (is_address(entry) or is_host(entry)):
            raise ValueError(f"the network entry {entry!r} is no address, range or host name")
    return NetworkRule(row["mode"], tuple(row["entries"]))


def read_settings(path: Path) -> Settings:
    """The settings in `path`, whole or not at all; `refused` with the reason otherwise."""
    sizes = ("memory_mb", "idle_suspend_min", "max_screens", "fresh_boot_h")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        row = fields(raw, {"version": int, "network": (dict, type(None)),
                           **dict.fromkeys(sizes, int)})
        if row["version"] != 1:
            raise ValueError(f"its version is {row['version']}, not 1")
        if small := [name for name in sizes if row[name] < 1]:
            raise ValueError(f"{small[0]} is below 1")
        return Settings(**{name: row[name] for name in sizes}, network=_rule(row["network"]))
    except FileNotFoundError:
        why = "the scheduler's daemon has not written it"
    except (OSError, ValueError, RefusalError) as exc:
        why = str(exc)
    raise RefusalError("refused", f"the machine's settings ({path}) cannot be used: {why}")


def write_private(path: Path, text: str) -> None:
    """Replace `path` in one step, readable by its owner alone, and on the disk when this
    returns.
    """
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    tmp.replace(path)
    sync_dir(path.parent)


def sync_dir(path: Path) -> None:
    """Put a directory's own changes on the disk: a rename or a removal that must hold."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
