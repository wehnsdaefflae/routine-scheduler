"""config.yaml's one runtime writer: a locked read-modify-write of the file, and the mirror
of what was saved onto the daemon's live `ServerConfig`.

Every save goes through `update_config`, so two concurrent saves never undo each other, and
only the fields a save NAMES are copied onto the live object — the install-time ones (homes,
bind, port, tokens) never move under a running process.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from rsched.core.paths import atomic_write_yaml, file_lock, read_yaml

from .server import ServerConfig, load_server_config


class ConfigFileMissingError(Exception):
    """The live config names no file, or the file is gone: there is nothing to rewrite."""

    def __init__(self) -> None:
        super().__init__("server config file not found")


def update_config(server: ServerConfig, mutate: Callable[[dict], None]) -> Path:
    """Read config.yaml, let `mutate` edit the raw mapping in place, write it back; returns
    the path, for `reload_into`. Raises `ConfigFileMissingError` when there is no file.

    Under the file's lock, because two saves run on two worker threads at once and an
    unlocked second write silently undoes the first. The write is atomic: engine processes
    load the file fresh mid-run, and a torn read is a broken run.
    """
    path = server.source
    if path is None or not path.exists():
        raise ConfigFileMissingError
    with file_lock(path.with_suffix(".lock")):
        raw = read_yaml(path, {})
        mutate(raw)
        atomic_write_yaml(path, raw)
    return path


def reload_into(server: ServerConfig, path: Path, *fields: str) -> list[str]:
    """Re-read config.yaml and copy the named fields onto the LIVE `server`; returns the
    loader's problems. The object is never rebound: every request and scheduler tick reads
    this one instance, so a save that is not mirrored is invisible until a restart.
    """
    fresh, problems = load_server_config(path)
    for field in fields:
        setattr(server, field, getattr(fresh, field))
    return problems


def rewrite_block(server: ServerConfig, key: str, mutate: Callable[[dict], None],
                  *mirror: str) -> list[str]:
    """Read-modify-write ONE top-level mapping of config.yaml (`endpoints`, `models`,
    `machines`) and mirror `mirror` onto the live `server`; returns the loader's problems.
    `mutate` is handed that block — empty when the key is absent — and edits it in place.
    """
    def apply(raw: dict) -> None:
        block = raw.get(key) or {}
        mutate(block)
        raw[key] = block

    return reload_into(server, update_config(server, apply), *mirror)
