"""Schedule-once: a one-shot fire of a routine at a future instant, and the request spool that
holds it until then.

Armed from the routine page or by a run holding the `scheduling` capability — possibly for
ANOTHER routine — so it cannot live in routine.yaml, which no run writes. Each armed one-shot
is `.control/schedule-once/<slug>/req-<id>.json`; the daemon's one-shot manager fires a due
request and DELETES it, and that consumption is the whole never-repeats guarantee. `state.json`
beside the requests is the daemon's fire ledger. Semantics: docs/schedule-once.md.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from rsched.core import spool
from rsched.core.ids import now_iso
from rsched.core.paths import read_json

# A relative fire-at like "+3d" / "+2h" / "+30m" / "+45s" — the common "re-check in N" case.
_REL = re.compile(r"^\+\s*(\d+)\s*([dhms])$", re.IGNORECASE)
_REL_UNIT = {"d": "days", "h": "hours", "m": "minutes", "s": "seconds"}
MAX_HORIZON = timedelta(days=366)   # a one-shot armed more than ~a year out is a typo, not a plan

_FAMILY = "schedule-once"
_PREFIX = "req"


def new_id() -> str:
    """A one-shot's handle — generated here, never client-supplied."""
    return f"so-{uuid.uuid4().hex[:8]}"


def parse_fire_at(value: str, now: datetime | None = None) -> datetime:
    """A fire-at spec as an aware UTC instant: an absolute ISO-8601 datetime (naive is read as
    UTC) or an offset from now ("+3d", "+2h", "+30m", "+45s"). Raises ValueError, with a
    sentence the caller can show, on an unparseable, past or absurdly far spec.
    """
    now = now or datetime.now(UTC)
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("fire_at is required (an ISO instant or a relative offset like '+3d')")
    try:
        if m := _REL.match(raw):
            fire = now + timedelta(**{_REL_UNIT[m.group(2).lower()]: int(m.group(1))})
        else:
            try:
                fire = datetime.fromisoformat(raw)
            except ValueError as exc:
                raise ValueError(
                    f"fire_at {raw!r} is not an ISO-8601 instant or a relative offset "
                    "like '+3d'/'+2h'/'+30m'") from exc
            if fire.tzinfo is None:
                fire = fire.replace(tzinfo=UTC)
        fire = fire.astimezone(UTC)
    except OverflowError as exc:
        # An offset or instant no datetime can hold is a typo like any other: callers catch
        # ValueError only.
        raise ValueError(f"fire_at {raw!r} is out of range — likely a typo") from exc
    if fire <= now:
        raise ValueError(f"fire_at {fire.isoformat()} is not in the future")
    if fire - now > MAX_HORIZON:
        raise ValueError(f"fire_at {fire.isoformat()} is more than a year out — likely a typo")
    return fire


# -- the request spool ------------------------------------------------------------------
# The web layer and the engine write one req-<id>.json per armed one-shot; the daemon consumes
# it on fire and keeps state.json.


def request_path(routines_home: Path, slug: str, req_id: str) -> Path:
    """Where one armed request lives; the file's presence IS the one-shot still being owed."""
    return spool.spool_dir(routines_home, _FAMILY, slug) / f"{_PREFIX}-{req_id}.json"


def arm(routines_home: Path, slug: str, *, fire_at: datetime, reason: str,
        requested_by: str) -> dict:
    """Record one armed one-shot durably and return the stored record, id included.
    `fire_at` must be an aware instant (see `parse_fire_at`).
    """
    record = {
        "id": new_id(),
        "fire_at": fire_at.astimezone(UTC).isoformat(),
        "reason": str(reason or ""),
        "requested_by": str(requested_by or ""),
        "created": now_iso(),
    }
    spool.write(routines_home, _FAMILY, slug, record,
                name=request_path(routines_home, slug, record["id"]).name)
    return record


def pending_requests(routines_home: Path, slug: str) -> list[Path]:
    """Armed request files in id order. Consumption picks by `fire_at`, so the listing order
    carries no meaning.
    """
    return spool.pending(routines_home, _FAMILY, slug, _PREFIX)


def request_id(path: Path) -> str:
    """The one-shot's handle, from its file's name — readable even where the file is not."""
    return path.stem.removeprefix(f"{_PREFIX}-")


def read_request(path: Path) -> dict:
    """One request record, {} when the file is gone or is not a JSON object."""
    record = read_json(path)
    return record if isinstance(record, dict) else {}


def cancel(routines_home: Path, slug: str, req_id: str | None = None) -> list[str]:
    """Delete one armed request by id, or every one on the slug when `req_id` is None, and
    return the ids removed: each is an ending the caller owes the hook stream
    (`scheduleproj.record_event`). Idempotent — one that is not armed is not in the answer.
    """
    ids = [req_id] if req_id is not None else [
        request_id(path) for path in pending_requests(routines_home, slug)]
    removed = []
    for one in ids:
        try:
            request_path(routines_home, slug, one).unlink()
        except FileNotFoundError:   # never armed, or fired meanwhile
            continue
        removed.append(one)
    return removed


def slugs_with_requests(routines_home: Path) -> list[str]:
    """Every routine with an armed one-shot waiting, in name order."""
    return spool.slugs_with(routines_home, _FAMILY, _PREFIX)


def read_state(routines_home: Path, slug: str) -> dict:
    """The daemon's fire ledger: `{last_fired, fires}`."""
    return spool.read_state(routines_home, _FAMILY, slug)


def write_state(routines_home: Path, slug: str, state: dict) -> None:
    """Replace the routine's fire ledger; the daemon's one-shot manager is its one writer."""
    spool.write_state(routines_home, _FAMILY, slug, state)


def describe(routines_home: Path, slug: str) -> dict:
    """The routine page's Schedule-once card: the armed one-shots, soonest first, and the fire
    ledger.
    """
    armed = []
    for path in pending_requests(routines_home, slug):
        record = read_request(path)
        if record:
            armed.append({"id": str(record.get("id")),
                          "fire_at": str(record.get("fire_at") or ""),
                          "reason": str(record.get("reason") or ""),
                          "requested_by": str(record.get("requested_by") or ""),
                          "created": str(record.get("created") or "")})
    armed.sort(key=lambda row: row["fire_at"])
    state = read_state(routines_home, slug)
    return {"armed": armed,
            "last_fired": str(state.get("last_fired") or ""),
            "fires": int(state.get("fires") or 0)}
