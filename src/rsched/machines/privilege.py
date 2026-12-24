"""Does a catalog machine's login act with ROOT rights?

A login that is root, can become root (sudo, admin, wheel) or commands a root daemon (docker,
lxd) turns every command a run sends into a command run as root, which puts the run under its
routine's root command check. Privilege is DISCOVERED on the box, never guessed from the user
name: `probe` asks through the `remote` util, the path a run connects by, and records the answer
under `.control/machine-privilege/`, keyed to the host, user and port it was probed as. A login
never probed is UNKNOWN, and unknown counts as root. Derived state: a lost record costs one probe.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

from rsched.config import MachineConfig, ServerConfig
from rsched.core.paths import atomic_write_json, read_json
from rsched.utils import utils_lib

from . import remote

log = logging.getLogger("rsched.machines.privilege")

PRIVILEGE_DIR = Path(".control") / "machine-privilege"
#: Groups whose members are root or one step from it: sudo/admin/wheel grant sudo on the common
#: distributions; docker and lxd run a root daemon a member can command.
ROOT_GROUPS = frozenset({"root", "sudo", "admin", "wheel", "docker", "lxd"})
#: Two lines the parser reads back, nothing else. `id` is POSIX, so every box answers it.
PROBE_COMMAND = 'printf "uid=%s\\ngroups=%s\\n" "$(id -u)" "$(id -Gn)"'
#: An engine probe waits this long: it runs before a run's first command, and a box that does
#: not answer by then stays unknown — counted as root — anyway.
ENGINE_PROBE_TIMEOUT_S = 20
#: The machines this process already asked, so an unreachable box costs one attempt per run.
_asked: set[str] = set()


def record_path(routines_home: Path, machine: str) -> Path:
    return routines_home / PRIVILEGE_DIR / f"{machine}.json"


def _login(mac: MachineConfig) -> dict:
    """What a record is keyed to: a record for another login reads as never probed."""
    return {"host": mac.host, "user": mac.user, "port": mac.port}


def parse(stdout: str) -> tuple[bool, str] | None:
    """`(privileged, why)` from PROBE_COMMAND's output, or None when it did not answer."""
    fields = dict(line.partition("=")[::2] for line in stdout.splitlines() if "=" in line)
    uid = fields.get("uid", "").strip()
    if not uid.isdigit():
        return None
    if uid == "0":
        return True, "logs in as uid 0 (root)"
    held = sorted(ROOT_GROUPS & set(fields.get("groups", "").split()))
    if held:
        return True, f"member of {', '.join(held)}"
    return False, f"uid {uid}, in none of {', '.join(sorted(ROOT_GROUPS))}"


def record(routines_home: Path, machine: str, mac: MachineConfig, *, privileged: bool,
           why: str) -> dict:
    """Write and return the record: `{machine, host, user, port, privileged, why, probed}`."""
    doc = {"machine": machine, **_login(mac), "privileged": privileged, "why": why,
           "probed": datetime.now(UTC).isoformat(timespec="seconds")}
    path = record_path(routines_home, machine)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, doc)
    return doc


def load(routines_home: Path, machine: str, mac: MachineConfig) -> dict | None:
    """The record for THIS login, or None when the box was never probed as it."""
    doc = read_json(record_path(routines_home, machine))
    if not isinstance(doc, dict) or not isinstance(doc.get("privileged"), bool):
        return None
    if any(doc.get(k) != v for k, v in _login(mac).items()):
        return None
    return doc


def privileged(routines_home: Path, machine: str, mac: MachineConfig) -> bool | None:
    """What the box said of this login — None when it was never asked."""
    doc = load(routines_home, machine, mac)
    return None if doc is None else bool(doc["privileged"])


def is_root(server: ServerConfig, machine: str) -> bool:
    """Does `machine`'s login count as root for the check? Yes unless the box said otherwise.
    A machine outside the catalog is not: the `remote` util cannot reach it either.
    """
    mac = (server.machines or {}).get(machine)
    return mac is not None and privileged(server.routines_home, machine, mac) is not False


def probe(server: ServerConfig, machine: str, *, timeout: int = 60) -> dict:
    """Ask the box who its login is, record the answer, and return it as
    `{privileged: bool | None, why}`. Never raises: an unreachable box stays UNKNOWN (None),
    its last record untouched, so it still counts as root.
    """
    mac = (server.machines or {}).get(machine)
    if mac is None:
        return {"privileged": None, "why": f"machine {machine!r} is not in the catalog"}
    try:
        code, out, err = remote.call(
            server, machine, ["exec", machine, "--command", PROBE_COMMAND, "--json"],
            timeout=timeout)
    except OSError as exc:
        return {"privileged": None, "why": f"probe failed: {exc}"}
    try:
        stdout = str(json.loads(out).get("stdout") or "") if code == 0 else ""
    except (ValueError, AttributeError):
        stdout = ""
    found = parse(stdout)
    if found is None:
        why = (err.strip() or out.strip() or f"remote util exited {code}")[:300]
        log.warning("machine %s privilege probe got no answer: %s", machine, why)
        return {"privileged": None, "why": f"probe got no answer: {why}"}
    return record(server.routines_home, machine, mac, privileged=found[0], why=found[1])


def ensure_probed(server: ServerConfig, names: list[str]) -> None:
    """Probe each named machine whose login was never probed — at most once per process, and
    one engine process is one run. Called at run start and by the root command check, so an
    unprivileged box is learned without anyone asking.
    """
    if not utils_lib.exists(server.libraries_home, remote.REMOTE_UTIL):
        return                               # nothing could connect to it anyway
    for name in names:
        mac = (server.machines or {}).get(name)
        if (mac is None or name in _asked
                or privileged(server.routines_home, name, mac) is not None):
            continue
        _asked.add(name)
        probe(server, name, timeout=ENGINE_PROBE_TIMEOUT_S)


def catalog_rows(server: ServerConfig) -> list[dict]:
    """The machine picker's rows: who each is, and whether its login counts as ROOT — which
    puts a run holding it under the routine's root command check.
    """
    return [{"name": m.name, "description": m.description, "host": m.host, "user": m.user,
             "tags": list(m.tags), "root": is_root(server, m.name)}
            for m in (server.machines or {}).values()]
