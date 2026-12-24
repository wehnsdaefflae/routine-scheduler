"""A one-shot on the hook stream: an armed request as a `schedule` hook, and its ending as a
later row about the same id.

The request spool (`schedule_once`) stays the SOURCE — the daemon fires from it alone, and
consuming a request is what keeps it from repeating. These rows exist so the stream can answer
"what fires later" for the whole instance, so every write here is best-effort: a row that
cannot be written never stops a one-shot being armed or fired. An ending never edits the
arming row, so a reader folds the lifecycle away before it orders what is left.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.hooks import store as hookstore
from rsched.hooks.model import Hook, addressee, split_addressee

#: What can happen to an armed one-shot, in the words the other surfaces use: the daemon's
#: ledger counts `fires`, a missed one is the `oneshot_skipped` health event, `cancelled` is
#: `schedule_once.cancel`. The arming is the hook itself, so it is not an event.
EVENTS = ("fired", "cancelled", "skipped")

#: Which of them END it: all three. A one-shot is consumed whichever way it ends, so no row
#: about it is ever owed a later fact.
TERMINAL_EVENTS = EVENTS

_SOURCE = "schedule_once"


def hook_of_request(record: dict, slug: str) -> Hook:
    """The hook an armed request IS: trigger `schedule` carrying the instant, delivery `fire`.

    The addressee is the routine that will RUN. `requested_by` is the origin: a one-shot armed
    by another routine fires the target, and is no message back to the arming one.
    """
    requested_by = str(record.get("requested_by") or "")
    return Hook(id=str(record.get("id") or ""), source=_SOURCE,
                trigger={"kind": "schedule", "at": str(record.get("fire_at") or "")},
                addressee=addressee("routine", slug),
                payload={"reason": str(record.get("reason") or ""),
                         "requested_by": requested_by},
                delivery="fire", disposition="open",
                origin={"routine": requested_by, "run_id": ""},
                ts=str(record.get("created") or "") or now_iso())


def request_of_hook(hook: Hook) -> tuple[str, dict]:
    """The exact inverse of `hook_of_request`: the slug it fires and the request record as the
    spool stores it. That the round trip is total is what shows the stream row loses nothing.
    """
    _kind, slug = split_addressee(hook.addressee)
    payload = hook.payload or {}
    return slug, {"id": hook.id,
                  "fire_at": str((hook.trigger or {}).get("at") or ""),
                  "reason": str(payload.get("reason") or ""),
                  "requested_by": str(payload.get("requested_by") or ""),
                  "created": hook.ts}


def record_armed(routines_home: Path, record: dict, slug: str) -> str:
    """Put an armed one-shot on the hook stream. Returns its hook id, "" when nothing was
    written; never raises into the arming path.
    """
    try:
        return hookstore.append(routines_home, hook_of_request(record, slug))
    except Exception:
        # Broad on purpose: a diagnostic may never break the arming it describes.
        return ""


def record_event(routines_home: Path, *, hook_id: str, event: str, detail: str = "") -> str:
    """One later fact about an armed one-shot — a member of `EVENTS`; anything else is refused
    rather than written. Returns the hook id, "" when nothing was written; never raises.
    """
    if event not in EVENTS:
        return ""
    try:
        return hookstore.append(routines_home, Hook(
            id=str(hook_id), source=_SOURCE,
            trigger={"kind": "schedule", "event": event},
            addressee=addressee("triage"), payload={"detail": str(detail or "")},
            delivery="fire", disposition="settled", origin={}, ts=now_iso()))
    except Exception:
        # Broad on purpose: a diagnostic may never break the fire it describes.
        return ""


def fires_at(hook: Hook) -> datetime | None:
    """The instant this hook fires, as UTC; None when the row carries no readable one — never
    "now", so an unreadable row cannot sort as imminent.
    """
    raw = str((hook.trigger or {}).get("at") or "")
    if not raw:
        return None
    try:
        when = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)


def due_before(hooks: Sequence[Hook], cutoff: datetime) -> list[Hook]:
    """Those of `hooks` firing at or before `cutoff`, soonest first. A hook with no readable
    instant is left out rather than treated as due.
    """
    dated = [(when, hook) for hook in hooks
             if (when := fires_at(hook)) is not None and when <= cutoff]
    return [hook for _when, hook in sorted(dated, key=lambda pair: pair[0])]
