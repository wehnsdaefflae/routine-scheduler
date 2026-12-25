"""Routine LANES — the temporal axis: which routines fire, in what order, on whose clock.

A lane is an ordered list of member records, a mid-chain-failure policy and, optionally, a cron:
a scheduled lane arms its sequential chain on its own cron (`lane_runs`) and SUPPRESSES every
member's own cron, so there is one fire path. A routine belongs to AT MOST ONE lane — in two
scheduled lanes it would fire twice — which is why timing is its own object, apart from shared
stores and tags. Instance-level operator state in `<routines_home>/.control/lanes.json`; this
module validates SHAPE only, and that a member slug names a real routine is the caller's check.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path

from croniter import croniter

from rsched.config.timezone import server_tz, zone_key
from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, file_lock, read_json

#: What happens to the rest of a chain when a member run fails: abort it, or fire the
#: remaining members anyway. A lane's own value may be None — inherit the instance default.
ON_FAILURE = ("stop", "continue")
DEFAULT_ON_FAILURE = "stop"

#: The `on_failure` argument of `update` when the caller is not changing it — distinct from an
#: explicit None (inherit the instance default), a tri-state a None default cannot express.
UNSET = object()

#: Where a lane's chain state lives (`lane_runs`), and its arm lock with it.
LANE_RUNS_DIR = Path(".control") / "lane-runs"


@dataclass
class LaneSchedule:
    """A lane as the `Schedulable` the fire math reads, so lanes and routines share its rules."""

    cron: str
    tz: str
    enabled: bool


def new_id() -> str:
    """A fresh lane id — server-generated, and an OPAQUE handle: nothing parses the prefix."""
    return f"lane-{uuid.uuid4().hex[:8]}"


def lanes_file(routines_home: Path) -> Path:
    return Path(routines_home) / ".control" / "lanes.json"


def arm_lock_path(routines_home: Path, lane_id: str) -> Path:
    """The flock a chain of this lane is armed under. It is the LANE's sidecar, not a chain's:
    it stays between chains and goes when the lane is deleted.
    """
    return Path(routines_home) / LANE_RUNS_DIR / f"{lane_id}.lock"


# ── reading ───────────────────────────────────────────────────────────────────────────────

def load(routines_home: Path) -> dict:
    """The whole store, normalized: `{default_on_failure, lanes: [...]}`. A missing or corrupt
    file reads as the empty store with the built-in default — never raises.
    """
    raw = read_json(lanes_file(routines_home))
    if not isinstance(raw, dict):
        raw = {}
    default = raw.get("default_on_failure")
    if default not in ON_FAILURE:
        default = DEFAULT_ON_FAILURE
    lanes = [_normalize(rec) for rec in raw.get("lanes") or [] if isinstance(rec, dict)]
    return {"default_on_failure": default, "lanes": lanes}


def _normalize(rec: dict) -> dict:
    """One stored row as a lane record. The store is hand-editable JSON and the scheduler
    reads it at boot, before any guard exists: a corrupt field degrades, it never raises.
    """
    on_failure = rec.get("on_failure")
    if on_failure not in ON_FAILURE:
        on_failure = None
    cron = str(rec.get("cron") or "").strip()
    if cron and not croniter.is_valid(cron):
        cron = ""
    return {
        "id": str(rec.get("id") or ""),
        "name": str(rec.get("name") or ""),
        "members": _clean_members(rec.get("members")),
        "on_failure": on_failure,       # None = inherit default_on_failure
        "cron": cron,                   # "" = unscheduled: fires only when armed
        "tz": _known_zone(rec.get("tz")),
        "paused": bool(rec.get("paused")),
        "created": str(rec.get("created") or ""),
    }


def _known_zone(tz: object) -> str:
    """A zone `ZoneInfo` accepts, or "" — which every reader turns into the server zone."""
    return zone_key(str(tz or ""))


def _clean_members(members: object) -> list[dict]:
    """An ordered, de-duplicated list of member records `{"slug"}` — the order is the fire
    order, the first record of a slug wins, and junk entries are dropped, never raised on.
    """
    out: list[dict] = []
    seen: set[str] = set()
    if isinstance(members, list):
        for m in members:
            if not isinstance(m, dict):
                continue
            s = str(m.get("slug") or "").strip()
            if s and s not in seen:
                seen.add(s)
                out.append({"slug": s})
    return out


def list_lanes(routines_home: Path) -> list[dict]:
    return load(routines_home)["lanes"]


def get(routines_home: Path, lane_id: str) -> dict | None:
    return next((lane for lane in list_lanes(routines_home) if lane["id"] == lane_id), None)


def default_on_failure(routines_home: Path) -> str:
    return load(routines_home)["default_on_failure"]


def member_slugs(lane: dict) -> list[str]:
    """The lane's member slugs in fire order."""
    return [m["slug"] for m in lane.get("members") or []]


def unknown_members(slugs: Iterable[str], known: Collection[str],
                    lane: dict | None = None) -> list[str]:
    """The slugs that may not JOIN a lane, sorted: they name no `known` routine. What `lane`, the
    one being edited, already holds is exempt — a routine deleted out of band would otherwise
    lock its lane against every edit that sends the members it keeps.
    """
    held = member_slugs(lane) if lane else ()
    return sorted(set(slugs) - set(known) - set(held))


def lane_of(routines_home: Path, slug: str) -> dict | None:
    """The ONE lane this routine belongs to, or None."""
    return next((lane for lane in list_lanes(routines_home) if slug in member_slugs(lane)), None)


def scheduled_lane_by_member(routines_home: Path) -> dict[str, dict]:
    """Each member slug → the lane WITH a schedule that fires it. A lane without a cron
    changes nothing about when its members fire, so its members are not keys.
    """
    return {m: lane for lane in list_lanes(routines_home) if lane["cron"]
            for m in member_slugs(lane)}


def scheduled_member_slugs(routines_home: Path) -> set[str]:
    """Every routine whose OWN cron is suppressed because a scheduled lane fires it."""
    return set(scheduled_lane_by_member(routines_home))


def schedulable(lane: dict) -> LaneSchedule:
    """The lane's schedule. A PAUSED lane reads as disabled, so it has no next fire; pause
    gates the cron only — an explicit arm still fires the chain. A row without a zone fires
    in the server's.
    """
    return LaneSchedule(cron=lane.get("cron") or "", tz=lane.get("tz") or server_tz(),
                        enabled=not lane.get("paused"))


# ── writing ───────────────────────────────────────────────────────────────────────────────

def check_cron(cron: str) -> str:
    """`cron` stripped, "" for none. Raises ValueError for an invalid expression."""
    cron = str(cron or "").strip()
    if cron and not croniter.is_valid(cron):
        raise ValueError(f"invalid cron expression {cron!r}")
    return cron


def _check_on_failure(value: object) -> None:
    if value is not None and value not in ON_FAILURE:
        raise ValueError(f"on_failure must be one of {ON_FAILURE} or null, got {value!r}")


def _save(routines_home: Path, data: dict) -> None:
    atomic_write_json(lanes_file(routines_home), data)


def _exclusive(routines_home: Path) -> AbstractContextManager[bool]:
    """The store's lock, held across every read-modify-write: the file is rewritten whole,
    and its writers are web-layer threads AND engine processes, which only a flock serializes.
    """
    return file_lock(lanes_file(routines_home).with_suffix(".lock"))


def _refuse_claimed(lanes: list[dict], members: list[dict], keep: str = "") -> None:
    """Raise ValueError naming every slug in `members` that a lane other than `keep` already
    holds — the one place the at-most-one-lane rule is enforced.
    """
    wanted = {m["slug"] for m in _clean_members(members)}
    taken = sorted(s for lane in lanes if lane["id"] != keep
                   for s in member_slugs(lane) if s in wanted)
    if taken:
        raise ValueError("a routine belongs to at most one lane; already claimed: "
                         + ", ".join(taken))


def set_default_on_failure(routines_home: Path, value: str) -> str:
    """Set the instance-wide mid-chain-failure default. Raises ValueError on a bad value."""
    if value not in ON_FAILURE:
        raise ValueError(f"on_failure must be one of {ON_FAILURE}, got {value!r}")
    with _exclusive(routines_home):
        data = load(routines_home)
        data["default_on_failure"] = value
        _save(routines_home, data)
    return value


def create(routines_home: Path, *, name: str, members: list[dict] | None = None,
           on_failure: str | None = None, cron: str = "", tz: str = "") -> dict:
    """Create a lane and return its record. `members` is an ordered list of `{"slug"}`
    records; `on_failure` None inherits the default; `cron` "" leaves it unscheduled.
    Raises ValueError on a bad value — including a member another lane already holds.
    """
    name = str(name or "").strip()
    if not name:
        raise ValueError("lane name is required")
    _check_on_failure(on_failure)
    rec: dict = {
        "id": new_id(),
        "name": name,
        "members": _clean_members(members),
        "on_failure": on_failure,
        "cron": check_cron(cron),
        "tz": _known_zone(tz),
        "paused": False,
        "created": now_iso(),
    }
    with _exclusive(routines_home):
        data = load(routines_home)
        _refuse_claimed(data["lanes"], members or [])
        data["lanes"].append(rec)
        _save(routines_home, data)
    return rec


def update(routines_home: Path, lane_id: str, *, name: str | None = None,
           members: list[dict] | None = None, on_failure: object = UNSET,
           cron: str | None = None, tz: str | None = None,
           paused: bool | None = None) -> dict | None:
    """Patch a lane in place — only the fields passed are touched — and return the updated
    record, or None if no lane has that id. `members` replaces the whole list; `on_failure`
    is a tri-state (UNSET leaves it, None inherits the default); `cron` "" clears the
    schedule, returning the members to their own crons. Raises ValueError on a bad value.
    """
    with _exclusive(routines_home):
        data = load(routines_home)
        lane = next((lane for lane in data["lanes"] if lane["id"] == lane_id), None)
        if lane is None:
            return None
        if name is not None:
            if not (stripped := str(name).strip()):
                raise ValueError("lane name cannot be empty")
            lane["name"] = stripped
        if members is not None:
            _refuse_claimed(data["lanes"], members, keep=lane_id)
            lane["members"] = _clean_members(members)
        if on_failure is not UNSET:
            _check_on_failure(on_failure)
            lane["on_failure"] = on_failure
        if cron is not None:
            lane["cron"] = check_cron(cron)
        if tz is not None:
            lane["tz"] = _known_zone(tz)
        if paused is not None:
            lane["paused"] = bool(paused)
        _save(routines_home, data)
        return lane


def delete(routines_home: Path, lane_id: str) -> bool:
    """Delete a lane by id; True if one was removed. Its members return to their own crons
    and nothing else about them changes. The lane's arm lock goes with it; an in-flight
    chain's own record is left to finish.
    """
    with _exclusive(routines_home):
        data = load(routines_home)
        before = len(data["lanes"])
        data["lanes"] = [lane for lane in data["lanes"] if lane["id"] != lane_id]
        if len(data["lanes"]) == before:
            return False
        _save(routines_home, data)
    arm_lock_path(routines_home, lane_id).unlink(missing_ok=True)
    return True
