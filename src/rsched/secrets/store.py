"""The two KEY=VALUE credential stores beside `config.yaml`: the central `secrets.env`, whose
names are shared across the instance and exposed to a routine by grant, and one
`secrets.d/<slug>.env` per routine, which belongs to that routine alone and shadows a central
name for it. Both live under the config dir, never in a routine's own directory, because a
routine repo is committed and pushed. Every write is a read-modify-write of a whole file under
that file's lock, written atomically at mode 0600; a value spanning lines is JSON-quoted onto
one line, and every other value is written raw.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from rsched.core.ids import is_slug
from rsched.core.paths import atomic_write, config_file, file_lock

SECRETS_FILE = "secrets.env"
SCOPED_DIR = "secrets.d"                             # one <slug>.env per routine
KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")     # a valid environment variable name


def secrets_path() -> Path:
    """The central store's file."""
    return config_file().parent / SECRETS_FILE


def scoped_path(slug: str) -> Path:
    """One routine's own store, `secrets.d/<slug>.env`. Derived from `secrets_path()`, so the
    two scopes cannot drift apart, and the slug is validated, so no name walks out of the
    directory.
    """
    if not is_slug(slug):
        raise ValueError(f"{slug!r} is not a valid routine slug")
    return secrets_path().parent / SCOPED_DIR / f"{slug}.env"


def load_secrets() -> dict[str, str]:
    """The central store. Never merged with a routine's own store here: the merge happens at
    injection, so a caller reasoning about exposure sees the shared names alone.
    """
    return _read(secrets_path())


def secret_keys() -> list[str]:
    """The central store's names — never values."""
    return sorted(load_secrets())


def load_routine_secrets(slug: str) -> dict[str, str]:
    """One routine's own secrets; {} when it has no store."""
    return _read(scoped_path(slug))


def routine_secret_keys(slug: str) -> list[str]:
    """One routine's own secret names — never values."""
    return sorted(load_routine_secrets(slug))


def set_secret(key: str, value: str) -> None:
    update_secret(key, lambda _old: value)


def delete_secret(key: str) -> bool:
    """Whether the central store held `key`."""
    return _update(secrets_path(), lambda store: store.pop(key, None) is not None)


def update_secret(key: str, edit: Callable[[str | None], str | None]) -> str | None:
    """Read-modify-write ONE central secret under the store's lock: `edit` gets the current
    value (None when unset) and returns the new one, or None to delete it; its result is
    returned. An exception from `edit` leaves the store untouched.
    """
    _check_key(key)

    def apply(store: dict[str, str]) -> str | None:
        new = edit(store.get(key))
        if new is None:
            store.pop(key, None)
        else:
            store[key] = new
        return new

    return _update(secrets_path(), apply)


def set_routine_secret(slug: str, key: str, value: str) -> None:
    _check_key(key)
    _update(scoped_path(slug), lambda store: store.__setitem__(key, value))


def delete_routine_secret(slug: str, key: str) -> bool:
    """Whether the routine's store held `key`."""
    return _update(scoped_path(slug), lambda store: store.pop(key, None) is not None)


def drop_routine_secrets(slug: str) -> bool:
    """Delete a routine's whole store, so a credential never outlives the routine entitled to
    it. Whether there was one.
    """
    path = scoped_path(slug)
    if not path.exists():
        return False
    path.unlink()
    return True


def _check_key(key: str) -> None:
    if not KEY_RE.match(key):
        raise ValueError(f"{key!r} is not a valid environment variable name")


def _update[T](path: Path, edit: Callable[[dict[str, str]], T]) -> T:
    """Apply `edit` to one store's map under that file's lock, writing the file back only
    when the map changed. Every setter goes through here: two concurrent edits that each read
    the file unlocked would undo one another.
    """
    with file_lock(path.with_name(f".{path.name}.lock")):
        store = _read(path)
        before = dict(store)
        result = edit(store)
        if store != before:
            _write(store, path)
        return result


def _read(path: Path) -> dict[str, str]:
    """One store file as {KEY: VALUE}; {} when missing. Comments, blank lines and lines whose
    key is not a variable name are skipped.
    """
    out: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            entry = line.strip()
            if entry and not entry.startswith("#") and "=" in entry:
                key, value = entry.split("=", 1)
                key = key.strip()
                if KEY_RE.match(key):
                    out[key] = _decode_value(value)
    return out


def _write(store: dict[str, str], path: Path) -> None:
    # the mode is set on the temp file, so the store is never readable wider than 0600
    atomic_write(path, "".join(f"{key}={_encode_value(value)}\n" for key, value in store.items()),
                 mode=0o600)


def _decode_value(raw: str) -> str:
    """A double-quoted JSON string is decoded (the multi-line form); any other value has its
    surrounding whitespace and wrapping quotes stripped.
    """
    value = raw.strip()
    if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
        try:
            decoded = json.loads(value)
            if isinstance(decoded, str):
                return decoded
        except ValueError:
            pass
    return value.strip('"').strip("'")


def _encode_value(value: str) -> str:
    """A value with a line break is JSON-quoted onto one line, so a pasted private key
    round-trips; any other value is written raw.
    """
    return json.dumps(value) if "\n" in value or "\r" in value else value
