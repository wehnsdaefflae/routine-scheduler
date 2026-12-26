"""The post-deploy checklist's reads: `/api/status`, the checkout's version, the zone database, the
scheduler's own files, the backup record, the owners of the state homes, and every routine's model
chain.

`run_checks` hands them to the pure verdicts in `postdeploy`. Read-only: nothing here restarts,
repairs or records anything, because each finding needs a different fix and the operator picks it.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rsched.config import ServerConfig, load_routine
from rsched.config.rolechecks import chain_problems, system_model_problems
from rsched.core.paths import config_file
from rsched.readmodels import backup_state
from rsched.sandbox import owncode, sandbox

from .postdeploy import (
    Check,
    PathStat,
    backup_freshness,
    build_skew,
    model_chain_depth,
    scheduler_code,
    served_identity,
    state_path_ownership,
    zone_database,
)

#: How long one status read may take. Short: an instance that does not answer is itself a finding,
#: and a person is waiting at a terminal for it.
STATUS_TIMEOUT_S = 10.0

#: How long, and how often, `await_status` asks again while the answer is one that time can change:
#: long enough to outlast the request burst after a restart.
STATUS_WAIT_S = 60.0
RETRY_S = 5.0
RETRYABLE = frozenset({"timeout", "refused", "server-error"})

#: How many files the ownership walk looks at: the homes grow without bound and may sit on a network
#: share. Hitting the cap is reported, never passed over.
WALK_FILE_CAP = 20000

#: The names of UTC a script or a config spells, and a wall time in each half of the year to read
#: them at.
UTC_NAMES = ("UTC", "Etc/UTC")
SEASONS = (datetime(2026, 1, 15, 12), datetime(2026, 7, 15, 12))  # noqa: DTZ001 — the zone is what is read


def read_status(url: str, token: str) -> tuple[dict | None, str]:
    """One `GET <url>/api/status`: (payload, ""), or (None, why) with `why` a `NO_ANSWER` key — or
    "unreachable" for a transport failure none of them names.
    """
    headers = {"User-Agent": "rsched-postdeploy/1",
               **({"Authorization": f"Bearer {token}"} if token else {})}
    try:
        # Inside the try: Request() raises on a url with no scheme, and a mistyped --url is a
        # finding, not a traceback.
        req = urllib.request.Request(f"{url.rstrip('/')}/api/status", headers=headers)  # noqa: S310
        if req.type not in ("http", "https"):
            return None, "bad-url"
        with urllib.request.urlopen(req, timeout=STATUS_TIMEOUT_S) as resp:  # noqa: S310
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        return None, "auth" if exc.code in (401, 403) else "server-error"
    except urllib.error.URLError as exc:
        return None, _why(exc.reason)
    except ValueError:
        return None, "bad-url"
    except OSError as exc:              # TimeoutError and a reset mid-read are OSErrors too
        return None, _why(exc)
    try:
        body = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return None, "not-status"
    return (body, "") if isinstance(body, dict) else (None, "not-status")


def _why(reason: object) -> str:
    """A transport failure as `read_status`'s why."""
    if isinstance(reason, TimeoutError):
        return "timeout"
    if isinstance(reason, (ConnectionRefusedError, ConnectionResetError, ConnectionAbortedError)):
        return "refused"
    return "unreachable"


def await_status(url: str, token: str, wait_s: float = STATUS_WAIT_S,
                 say: Callable[[str], None] | None = None) -> tuple[dict | None, str, int]:
    """`read_status`, asked again every `RETRY_S` until `wait_s` is spent, while the why is
    `RETRYABLE`. Returns (payload, why, attempts).

    A daemon that has just restarted is the one this is for, and the one least able to answer at
    once. `say` tells a waiting person why it waits.
    """
    deadline = time.monotonic() + wait_s
    attempts = 0
    while True:
        status, why = read_status(url, token)
        attempts += 1
        if status is not None or why not in RETRYABLE or time.monotonic() + RETRY_S > deadline:
            return status, why, attempts
        if say is not None:
            say(f"{url}: {why} on attempt {attempts} — retrying for up to "
                f"{max(0, round(deadline - time.monotonic()))} s more")
        _sleep(RETRY_S)


def _sleep(seconds: float) -> None:
    """`time.sleep`, named so a test can make the wait free."""
    time.sleep(seconds)


def checkout_version(repo: Path | None) -> str:
    """`__version__` as the checkout's own source spells it, "" if unreadable.

    Read as text, never as `rsched.__version__`: this process may have been started from another
    tree than the one that was deployed.
    """
    if not repo:
        return ""
    try:
        text = (repo / "src" / "rsched" / "__init__.py").read_text(encoding="utf-8")
    except OSError:
        return ""
    m = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', text, re.MULTILINE)
    return m.group(1) if m else ""


def utc_offsets(zone: Callable[[str], tzinfo] = ZoneInfo,
                ) -> dict[str, tuple[timedelta, timedelta] | None]:
    """What each name of UTC is off by in January and in July in this process's zone database;
    None for a name it does not have. `zone` is the lookup.
    """
    offsets: dict[str, tuple[timedelta, timedelta] | None] = {}
    for name in UTC_NAMES:
        try:
            tz = zone(name)
        except ZoneInfoNotFoundError:
            offsets[name] = None
            continue
        winter, summer = (tz.utcoffset(at) or timedelta() for at in SEASONS)
        offsets[name] = (winter, summer)
    return offsets


def daemon_homes(server: ServerConfig) -> list[Path]:
    """The homes the daemon itself writes, each once. Taken from the config:
    `deploy/state-paths.sh` lists what a migration must carry, which includes homes no rsched
    process writes.
    """
    return list(dict.fromkeys((server.routines_home, server.conversations_home,
                               server.background_home, server.libraries_home,
                               config_file().parent)))


def owner_stats(homes: list[Path], reference: int) -> tuple[list[PathStat], bool]:
    """Each home, plus every file under it not owned by `reference` — and whether the walk stopped
    at `WALK_FILE_CAP`. One foreign file inside a correctly owned home is the defect looked for.
    """
    stats: list[PathStat] = []
    seen = 0
    for home in homes:
        try:
            uid = home.stat().st_uid
        except OSError:
            stats.append(PathStat(str(home), exists=False))
            continue
        stats.append(PathStat(str(home), exists=True, uid=uid))
        for path in _files_under(home):
            if seen == WALK_FILE_CAP:
                return stats, True
            seen += 1
            try:
                uid = path.lstat().st_uid
            except OSError:
                continue
            if uid != reference:
                stats.append(PathStat(str(path), exists=True, uid=uid))
    return stats, False


def _files_under(home: Path) -> Iterator[Path]:
    """Every file below `home` outside the rebuildable trees; an unreadable directory is skipped."""
    for root, dirs, files in os.walk(home):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".venv", "node_modules")]
        yield from (Path(root) / name for name in files)


def daemon_uid(server: ServerConfig) -> int:
    """The uid the daemon writes as: whoever owns the routines home, -1 when that cannot be read.

    Not `os.getuid()`: run as root through `docker compose exec`, every root-owned file — the
    defect — would compare equal.
    """
    try:
        return server.routines_home.stat().st_uid
    except OSError:
        return -1


def fleet_chain_problems(server: ServerConfig) -> tuple[list[str], int, bool]:
    """Every model role that cannot fail over, how many routines were read, and whether there was a
    model catalog to read at all — without one, no role is checked and the list is empty.

    A disabled routine counts: enabled tomorrow, it runs on the chain it has today.
    """
    if not server.models:
        return [], 0, False
    problems = system_model_problems(server)
    routines = 0
    home = server.routines_home
    for path in sorted(home.iterdir()) if home.is_dir() else ():
        if not path.is_dir() or path.name.startswith("."):
            continue
        cfg, _problems = load_routine(path)
        if cfg is None:
            continue                      # an unparseable config is `rsched validate`'s finding
        routines += 1
        problems.extend(f"{path.name}: {line}" for line in chain_problems(server, cfg.models))
    return problems, routines, True


def run_checks(server: ServerConfig, url: str, source: str, *, wait_s: float = STATUS_WAIT_S,
               say: Callable[[str], None] | None = None) -> tuple[list[Check], dict | None]:
    """The whole checklist against a live instance, in `CHECK_NAMES` order, and the status it read —
    returned so the record describes the reading the operator saw, not a second one. `source` says
    where `url` came from; `wait_s` is how long a silent instance is asked again.
    """
    status, why, attempts = await_status(url, server.token, wait_s, say)
    reference = daemon_uid(server)
    stats, truncated = (owner_stats(daemon_homes(server), reference)
                        if reference >= 0 else ([], False))
    try:
        state, detail = backup_state.staleness(routines_home=server.routines_home)
    except OSError as exc:              # a vanished share is a finding, not a crash
        state, detail = "unknown", f"reading the backup record raised {exc!r}"
    chains, routines, catalog_read = fleet_chain_problems(server)
    return ([served_identity(url, status, source, why, attempts),
             build_skew(status, checkout_version(server.source_repo),
                        str(server.source_repo or "")),
             zone_database(utc_offsets()),
             scheduler_code(owncode.exposed(sandbox.toolchain()[1]), owncode.shared_packages()),
             backup_freshness(state, detail),
             state_path_ownership(stats, reference, truncated),
             model_chain_depth(chains, routines, catalog_read)], status)
