"""Which zone a schedule is in: the server's own, detected, and the check a stored zone passes.

Every zone this module hands out is one `ZoneInfo` loads. The server's zone is written beside
every cron the console saves, so a source naming no loadable zone is skipped, never passed on:
an unknown zone reaching the scheduler unwinds its tick.
"""

from __future__ import annotations

import os
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

#: Where a host — or a container, through its read-only bind mounts — names its zone.
ETC_TIMEZONE = Path("/etc/timezone")
ETC_LOCALTIME = Path("/etc/localtime")


def server_tz() -> str:
    """The server's IANA zone name, from the first source naming a zone `ZoneInfo` loads: the
    TZ env var, /etc/timezone, the /etc/localtime symlink — else 'UTC'. Never raises.

    /etc/timezone comes before the symlink because it follows the host into a container, where a
    symlink of the image's own would name the image's zone. A source that names no loadable zone
    (a POSIX rule string, a typo, a path outside any `zoneinfo/`) falls through.
    """
    for read in (_tz_env, _etc_timezone, _localtime_link):
        try:
            zone = zone_key(read())
        except (OSError, RuntimeError, ValueError):
            continue        # an unreadable source names nothing (RuntimeError: a symlink loop)
        if zone:
            return zone
    return "UTC"


def _tz_env() -> str:
    return os.environ.get("TZ", "")


def _etc_timezone() -> str:
    return ETC_TIMEZONE.read_text(encoding="utf-8")


def _localtime_link() -> str:
    return str(ETC_LOCALTIME) if ETC_LOCALTIME.is_symlink() else ""


def zone_key(name: str) -> str:
    """`name` as a key `ZoneInfo` loads, or "" when it names none. The POSIX leading colon is
    dropped; a path becomes the key under its `zoneinfo/` (resolved first, so a symlink names
    its target's zone and a plain file names none).
    """
    name = name.strip().lstrip(":")
    if name.startswith("/"):
        resolved = str(Path(name).resolve())
        name = resolved.split("zoneinfo/", 1)[1] if "zoneinfo/" in resolved else ""
    if not name:
        return ""
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ""
    return name


def known_tz(v: str) -> str:
    """`v` unchanged when `ZoneInfo` loads it; ValueError otherwise — the validator of every
    stored `tz`, so a typo is a config problem at load or save and not an error in the tick.
    """
    try:
        ZoneInfo(v)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"unknown timezone {v!r}") from exc
    return v


def default_tz() -> str:
    """The zone a schedule is in when none was named: the server's, the one the console's
    schedule editor speaks and writes beside every cron it saves. Checked once more here
    because a field default is never validated.
    """
    try:
        return known_tz(server_tz())
    except ValueError:
        return "UTC"
