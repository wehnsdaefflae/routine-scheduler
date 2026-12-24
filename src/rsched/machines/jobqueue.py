"""The job queue of an EXCLUSIVE machine — one whose compute runs one job at a time — as the
scheduler sees it.

The queue lives ON THE BOX: tickets under the machine's own job root, ordered fair-share and
enforced by the `remote` util, so it survives a daemon restart and a human on the machine. This
module is the READ MODEL: `refresh` mirrors each queue into `.control/machine-queue/<name>.json`
on a TTL, so no reader costs an SSH session. A queue that could not be read is UNKNOWN, never
empty: a run told the machine is free because the box is down is the collision it exists to stop.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core.paths import atomic_write_json, read_json
from rsched.secrets import secrets as secret_store

from . import remote

log = logging.getLogger("rsched.machines.jobqueue")

QUEUE_DIR = Path(".control") / "machine-queue"
#: A mirror older than this is not shown as truth: it reads as unknown, never as empty.
STALE_AFTER_S = 900
#: How old a mirror may get before `refresh` re-reads the box. Every read is an SSH session
#: and an interpreter boot on the box, so the rate is set by what READERS tolerate
#: (STALE_AFTER_S), not by how often the daemon looks.
REFRESH_AFTER_S = 60


def mirror_path(routines_home: Path, machine: str) -> Path:
    return routines_home / QUEUE_DIR / f"{machine}.json"


def save(routines_home: Path, machine: str, tickets: list[dict], *, error: str = "") -> dict:
    """Write one machine's mirror. `error` records an unreachable box rather than an empty
    queue — the two must never look the same to a reader.
    """
    doc = {"machine": machine, "fetched": datetime.now(UTC).isoformat(),
           "tickets": tickets, "error": error}
    path = mirror_path(routines_home, machine)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, doc)
    return doc


def load(routines_home: Path, machine: str) -> dict:
    """`{machine, fetched, tickets, error, stale}` — the mirror as a reader sees it.

    A mirror whose `tickets` is not a list read nothing from the box, so it is STALE, never
    an empty queue.
    """
    doc = read_json(mirror_path(routines_home, machine))
    if not isinstance(doc, dict):
        return {"machine": machine, "fetched": "", "tickets": [], "error": "", "stale": True}
    tickets = doc.get("tickets")
    doc["tickets"] = ([t for t in tickets if isinstance(t, dict)]
                      if isinstance(tickets, list) else [])
    doc.setdefault("error", "")
    doc["stale"] = not isinstance(tickets, list) or _stale(str(doc.get("fetched") or ""))
    return doc


def _stale(fetched: str, max_age_s: float = STALE_AFTER_S) -> bool:
    """No readable, AWARE `fetched` stamp is no evidence of freshness — a naive one is as
    unreadable as a malformed one.
    """
    if not fetched:
        return True
    try:
        age = (datetime.now(UTC) - datetime.fromisoformat(fetched)).total_seconds()
    except (TypeError, ValueError):
        return True
    return age > max_age_s


def position_of(tickets: list[dict], job: str) -> int | None:
    """1-based place in the queue AS THE BOX ORDERED IT, or None when the job is not queued.

    Never re-sorts. The box orders over the whole round — the turns already spent plus the
    ones waiting — and the mirror holds only the waiting half, so an order derived here would
    disagree with the machine. The ordering's one definition is the `remote` util's
    `fair_share_order`.
    """
    for i, t in enumerate(tickets, start=1):
        if str(t.get("job") or "") == job:
            return i
    return None


def capability_note(routines_home: Path, machine: str, slug: str) -> str:
    """The clause the CAPABILITIES section carries for an exclusive machine: whether the
    compute is free, how many jobs are queued, which are this routine's own — and that a
    queued job costs the run nothing, so it should pick other work rather than wait.
    """
    doc = load(routines_home, machine)
    if doc["error"] or doc["stale"]:
        why = doc["error"] or "the queue has not been read recently"
        return (f" · COMPUTE QUEUE UNKNOWN ({why}) — submit if you need it, but do not assume "
                "the machine is free")
    tickets = doc["tickets"]
    if not tickets:
        return " · COMPUTE FREE (no jobs queued)"
    running = [t for t in tickets if t.get("state") == "running"]
    mine = [t for t in tickets if str(t.get("holder") or "") == slug]
    bits = [f"{len(tickets)} job(s) queued"]
    if running:
        bits.append(f"{running[0].get('holder', '?')} is running now")
    if mine:
        places = ", ".join(f"#{position_of(tickets, str(t.get('job')))}" for t in mine)
        bits.append(f"yours: {places}")
    return (" · COMPUTE QUEUED — " + "; ".join(bits)
            + ". Submitting adds you to the rotation and returns immediately; it does NOT block "
              "this run, so spend the run on work that does not need this machine")


# ── refresh ───────────────────────────────────────────────────────────────────────────────

def _read_box(server: ServerConfig, machine: str, secrets: dict[str, str],
              timeout: int) -> tuple[list[dict], str]:
    """`(tickets, error)` as the box reports its queue now; an error means nothing was read."""
    try:
        code, stdout, stderr = remote.call(server, machine, ["queue", machine, "--json"],
                                           timeout=timeout, secrets=secrets)
    except OSError as exc:
        return [], str(exc)
    if code != 0:
        return [], (stderr.strip() or stdout.strip() or f"remote util exited {code}")[:300]
    try:
        payload = json.loads(stdout)
        tickets = payload.get("tickets") if isinstance(payload, dict) else None
    except ValueError:
        tickets = None
    if not isinstance(tickets, list):
        return [], ("the remote util did not report a queue (is it new enough to support "
                    "`remote queue`?)")
    return tickets, ""


def _record(routines_home: Path, machine: str, tickets: list[dict], *,
            error: str, was: str) -> dict:
    """Save one mirror and log the moment a machine starts or stops answering.

    Only the TRANSITION is logged: a box that is down stays down for hours, and a line per
    attempt would bury the daemon log. The mirror itself carries the current reason.
    """
    if error and not was:
        log.warning("machine %s queue unreadable: %s", machine, error)
    elif was and not error:
        log.info("machine %s queue readable again", machine)
    return save(routines_home, machine, tickets, error=error)


def refresh(server: ServerConfig, *, timeout: int = 60) -> dict[str, dict]:
    """Re-read every EXCLUSIVE machine whose mirror is older than REFRESH_AFTER_S and rewrite
    it; `{name: doc}` for the machines actually re-read.

    A machine that cannot be reached is recorded with its reason, never raised. It is
    re-attempted on the same clock as a healthy one, which bounds the SSH attempts an
    unreachable box can pile onto the caller.
    """
    # machine -> the error its mirror last recorded, for the machines due a re-read
    due: dict[str, str] = {}
    for name, mac in (server.machines or {}).items():
        if not mac.exclusive:
            continue
        doc = load(server.routines_home, name)
        if _stale(str(doc.get("fetched") or ""), REFRESH_AFTER_S):
            due[name] = str(doc.get("error") or "")
    if not due:
        return {}
    secrets = secret_store.load_secrets()
    out: dict[str, dict] = {}
    for name, was in due.items():
        tickets, error = _read_box(server, name, secrets, timeout)
        out[name] = _record(server.routines_home, name, tickets, error=error, was=was)
    return out
