"""The machine's users: one per routine, conversation or background owner, each with a uid that is
never given to another and a home disk of its own.
"""

from __future__ import annotations

import json
import re
import secrets
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .config import RUN_HOMES, Environment, write_private
from .wire import RefusalError, fields

FIRST_UID = 20000
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}")


@dataclass(frozen=True)
class User:
    """The root routine's home and directory name; its children run as the same user."""

    home: str
    slug: str

    @classmethod
    def parse(cls, raw: dict) -> User:
        """The user a request names."""
        row = fields(raw, {"home": str, "slug": str})
        if row["home"] not in RUN_HOMES or not _SLUG.fullmatch(row["slug"]):
            raise RefusalError("bad_request", f"no such user: {row['home']}/{row['slug']}")
        return cls(row["home"], row["slug"])

    def __str__(self) -> str:
        return f"{self.home}/{self.slug}"


class Users:
    """`users.json` and the home disks."""

    def __init__(self, env: Environment, clock: Callable[[], float]) -> None:
        self._env = env
        self._clock = clock
        self._path = env.state / "users.json"
        self._homes = env.state / "homes"
        self._lock = threading.Lock()

    def _read(self) -> dict:
        """The register. One that is there and cannot be read is an error: beginning a new one would
        give uids out twice.
        """
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"version": 1, "next_uid": FIRST_UID, "users": {}}
        except (OSError, ValueError) as exc:
            raise RefusalError("refused", f"the machine's users ({self._path}) cannot be read: "
                                          f"{exc}") from None
        if not isinstance(raw, dict) or raw.get("version") != 1:
            raise RefusalError("refused", f"{self._path} is not a register of version 1")
        return raw

    def uid(self, user: User) -> int:
        """The user's uid, given now when it has none."""
        with self._lock:
            register = self._read()
            row = register["users"].get(str(user))
            if row is None:
                row = {"uid": register["next_uid"], "created": self._clock()}
                register["next_uid"] += 1
                register["users"][str(user)] = row
                write_private(self._path, json.dumps(register, indent=1))
            return row["uid"]

    def known(self) -> dict[str, int]:
        """Every user's uid."""
        with self._lock:
            return {name: row["uid"] for name, row in self._read()["users"].items()}

    def forget(self, user: User) -> bool:
        """Delete the user and its home; False for one that never was. The caller made sure that it
        is logged off.
        """
        with self._lock:
            register = self._read()
            known = register["users"].pop(str(user), None) is not None
            self._disk(user).unlink(missing_ok=True)
            if known:
                write_private(self._path, json.dumps(register, indent=1))
            return known

    def _disk(self, user: User) -> Path:
        return self._homes / f"{user.home}--{user.slug}.img"

    def home_disk(self, user: User, uid: int) -> Path:
        """The user's home disk, made on first use. It gets its name only once it holds a
        filesystem: it is kept for good, and a half-made one would never mount.
        """
        disk = self._disk(user)
        if disk.exists():
            return disk
        self._homes.mkdir(parents=True, mode=0o700, exist_ok=True)
        fresh = self._homes / f".{secrets.token_hex(4)}.new"
        try:
            with fresh.open("wb") as fh:
                fh.truncate(self._env.home_gb * 2**30)
            fresh.chmod(0o600)
            subprocess.run(["mkfs.ext4", "-q", "-L", "machine-home", "-E",
                            f"root_owner={uid}:{uid}", str(fresh)],
                           check=True, capture_output=True, timeout=120)
            fresh.replace(disk)
        except (OSError, subprocess.SubprocessError) as exc:
            raise RefusalError("refused",
                               f"the home disk of {user} cannot be made: {exc}") from None
        finally:
            fresh.unlink(missing_ok=True)
        return disk
