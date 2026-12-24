"""The ONE durable request-spool mechanic: a `.control/<family>/<slug>/` directory of small
JSON files that producers write atomically and the daemon consumes and unlinks.

A rider's own module keeps only its vocabulary — family name, prefix, what its records mean;
everything mechanical is here. Consumption is the daemon's: it fires an entry and unlinks it,
or DROPS one it can never act on with a log line saying so, because an entry that vanishes
silently reads exactly like one that was handled. A chrono-named spool sorts in queue order;
an id-addressed one passes its own `name`, its consumption order being semantic.
"""

from __future__ import annotations

import logging
import time
import uuid
from pathlib import Path

from .ids import run_ts
from .paths import atomic_write_json, read_json

log = logging.getLogger("rsched.core.spool")


def spool_dir(routines_home: Path, family: str, slug: str) -> Path:
    return routines_home / ".control" / family / slug


def chrono_name(prefix: str) -> str:
    """A filename that sorts in QUEUE order: a second-resolution stamp, then a zero-padded
    nanosecond sample that orders a same-second burst, then random hex that only de-collides
    parallel writers.
    """
    return f"{prefix}-{run_ts()}-{time.time_ns():020d}-{uuid.uuid4().hex[:6]}.json"


def write(routines_home: Path, family: str, slug: str, record: dict,
          *, prefix: str = "", name: str = "") -> Path:
    """Write one spool entry atomically. `prefix` gets a chrono name; `name` is taken
    verbatim (id-addressed spools). Exactly one of the two must be given.
    """
    if bool(prefix) == bool(name):
        raise ValueError("pass exactly one of prefix/name")
    return atomic_write_json(
        spool_dir(routines_home, family, slug) / (name or chrono_name(prefix)), record)


def pending(routines_home: Path, family: str, slug: str, prefix: str) -> list[Path]:
    """Unconsumed entries in filename order — queue order for chrono-named spools."""
    d = spool_dir(routines_home, family, slug)
    return sorted(d.glob(f"{prefix}-*.json")) if d.is_dir() else []


def slugs_with(routines_home: Path, family: str, prefix: str) -> list[str]:
    """Every slug with at least one unconsumed entry in this family, in name order — what a
    daemon manager iterates on its tick.
    """
    root = routines_home / ".control" / family
    if not root.is_dir():
        return []
    return sorted(d.name for d in root.iterdir()
                  if d.is_dir() and any(d.glob(f"{prefix}-*.json")))


def read_state(routines_home: Path, family: str, slug: str) -> dict:
    """The daemon-maintained fire ledger beside one slug's entries ({} when there is none).
    Derived state, never config: a hand-broken or missing file reads as "nothing has fired
    yet" rather than failing a tick.
    """
    st = read_json(spool_dir(routines_home, family, slug) / "state.json")
    return st if isinstance(st, dict) else {}


def write_state(routines_home: Path, family: str, slug: str, state: dict) -> None:
    atomic_write_json(spool_dir(routines_home, family, slug) / "state.json", state)


def drop(paths: list[Path], *, what: str, slug: str, reason: str) -> None:
    """Consume entries UNFIRED, and say so in the daemon log. `what` names the family in the
    operator's own words ("trigger events", "schedule-once requests").
    """
    for p in paths:
        p.unlink(missing_ok=True)
    log.warning("%s dropped routine=%s count=%d (%s)", what, slug, len(paths), reason)
