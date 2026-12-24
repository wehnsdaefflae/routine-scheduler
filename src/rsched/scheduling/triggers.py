"""Event triggers: the `triggers:` list of a routine.yaml and the durable event spool.

A trigger fires a routine on an EXTERNAL event, beside its cron. Each entry is `{id, type, …}`
with its type's own keys; one type exists, `webhook` (POST /api/webhooks/<slug>/<token>). The
web layer only RECORDS an event — one file under `.control/triggers/<slug>/` — and the daemon's
trigger manager turns the spool into fires on its tick, so spawning, one run per routine and
the slot pools stay the daemon's. `state.json` beside the events is the daemon's fire ledger.
Semantics: docs/triggers.md.
"""

from __future__ import annotations

import secrets
import uuid
from collections import Counter
from pathlib import Path

from rsched.core import spool
from rsched.core.ids import now_iso
from rsched.core.paths import read_json

TRIGGER_TYPES = ("webhook",)
#: Minimum seconds between trigger-initiated fires of one routine. It makes a leaked hook URL
#: boring: however hard it is hammered, at most one run per window, the rest coalesce.
DEFAULT_COOLDOWN_S = 60
MAX_PAYLOAD_BYTES = 64 * 1024   # a webhook body past this is rejected 413, never stored
MAX_PENDING_EVENTS = 32         # spool cap per routine — past it new events are rejected 429

_FAMILY = "triggers"
_PREFIX = "evt"


# -- the config shape -------------------------------------------------------------------


def new_webhook_trigger() -> dict:
    """A fresh webhook entry, ready to append to routine.yaml `triggers:`. Its id and token
    are always server-generated: the token IS the hook's auth (the route takes no bearer).
    """
    return {"id": f"t-{uuid.uuid4().hex[:8]}", "type": "webhook",
            "token": secrets.token_urlsafe(24),
            "cooldown_s": DEFAULT_COOLDOWN_S, "created": now_iso()}


def hook_path(slug: str, trigger: dict) -> str:
    """The URL path a third party POSTs to (the console prefixes its own origin)."""
    return f"/api/webhooks/{slug}/{trigger.get('token', '')}"


def webhook_tokens(routine_data: object) -> list[str]:
    """Every webhook token a parsed routine.yaml carries — the one credential the scheduler
    itself writes into a routine's config. Read here because the entry's shape is this
    module's: a redactor spelling the key for itself would miss the next token-bearing type.
    """
    entries = routine_data.get("triggers") if isinstance(routine_data, dict) else None
    tokens: list[str] = []
    for entry in entries if isinstance(entries, list) else []:
        token = entry.get("token") if isinstance(entry, dict) else None
        if isinstance(token, str) and token.strip():
            tokens.append(token)
    return tokens


def with_defaults(entry: dict) -> dict:
    """`entry` with its default `cooldown_s` spelled out, as `validate_triggers` leaves it —
    so a row that names the default and one that omits it compare equal.
    """
    return {"cooldown_s": DEFAULT_COOLDOWN_S, **entry}


def validate_triggers(raw: object) -> tuple[list[dict], list[str]]:
    """Canonicalize a routine.yaml `triggers:` value into `(entries, problems)`.

    Fail closed: an invalid entry is reported and DROPPED — a malformed webhook must never be
    token-matchable, and a type nothing can fire is not config to preserve. A valid one passes
    through verbatim, so per-type keys survive, with an absent `cooldown_s` filled in.
    """
    if raw is None:
        return [], []
    if not isinstance(raw, list):
        return [], ["triggers: expected a list"]
    entries: list[dict] = []
    problems: list[str] = []
    seen: set[str] = set()
    for i, item in enumerate(raw):
        where = f"triggers[{i}]"
        if not isinstance(item, dict):
            problems.append(f"{where}: expected a mapping")
            continue
        entry = dict(item)
        ttype = str(entry.get("type") or "")
        tid = str(entry.get("id") or "")
        if ttype not in TRIGGER_TYPES:
            problems.append(f"{where}: unknown type {ttype!r} "
                            f"(expected one of {TRIGGER_TYPES})")
            continue
        if not tid:
            problems.append(f"{where}: missing id")
            continue
        if tid in seen:
            problems.append(f"{where}: duplicate id {tid!r}")
            continue
        cooldown = entry.get("cooldown_s", DEFAULT_COOLDOWN_S)
        if isinstance(cooldown, bool) or not isinstance(cooldown, int) or cooldown < 0:
            problems.append(f"{where}: cooldown_s must be a non-negative integer "
                            f"(got {cooldown!r}; using {DEFAULT_COOLDOWN_S})")
            cooldown = DEFAULT_COOLDOWN_S
        entry["cooldown_s"] = cooldown
        if ttype == "webhook" and not str(entry.get("token") or "").strip():
            problems.append(f"{where}: webhook trigger without a token — dropped "
                            "(recreate it on the routine page)")
            continue
        seen.add(tid)
        entries.append(entry)
    return entries, problems


# -- the event spool --------------------------------------------------------------------
# The web layer writes one evt-*.json per accepted event; the daemon consumes them and keeps
# state.json.


def write_event(routines_home: Path, slug: str, *, trigger_id: str, payload: str,
                content_type: str = "", client: str = "") -> Path:
    """Record one trigger event durably. Its name sorts a same-second burst in queue order."""
    return spool.write(routines_home, _FAMILY, slug,
                       {"trigger": trigger_id, "ts": now_iso(), "payload": payload,
                        "content_type": content_type, "client": client}, prefix=_PREFIX)


def pending_events(routines_home: Path, slug: str) -> list[Path]:
    """Unconsumed event files, oldest first."""
    return spool.pending(routines_home, _FAMILY, slug, _PREFIX)


def slugs_with_events(routines_home: Path) -> list[str]:
    """Every routine with an unconsumed event, in name order."""
    return spool.slugs_with(routines_home, _FAMILY, _PREFIX)


def read_state(routines_home: Path, slug: str) -> dict:
    """The daemon's fire ledger: `{last_fired, fires, triggers: {id: {last_fired, events}}}`."""
    return spool.read_state(routines_home, _FAMILY, slug)


def write_state(routines_home: Path, slug: str, state: dict) -> None:
    """Replace the routine's fire ledger; the daemon's trigger manager is its one writer."""
    spool.write_state(routines_home, _FAMILY, slug, state)


def describe_triggers(routines_home: Path, slug: str, entries: list[dict]) -> list[dict]:
    """The routine page's Triggers rows: each entry's config, its ledger counters and its live
    pending count. The webhook URL path rides along token and all — the detail API is
    bearer-authed, and the operator copying the secret is the point.
    """
    if not entries:
        return []
    ledger = read_state(routines_home, slug).get("triggers")
    per_trigger: dict = ledger if isinstance(ledger, dict) else {}
    pending: Counter[str] = Counter()
    for path in pending_events(routines_home, slug):
        event = read_json(path)
        if isinstance(event, dict):
            pending[str(event.get("trigger"))] += 1
    rows = []
    for entry in entries:
        tid = str(entry.get("id"))
        counters = per_trigger.get(tid)
        mine: dict = counters if isinstance(counters, dict) else {}
        ttype = str(entry.get("type"))
        rows.append({"id": tid, "type": ttype,
                     "cooldown_s": int(entry.get("cooldown_s") or 0),
                     "created": str(entry.get("created") or ""),
                     "url_path": hook_path(slug, entry) if ttype == "webhook" else "",
                     "last_fired": str(mine.get("last_fired") or ""),
                     "events": int(mine.get("events") or 0),
                     "pending": pending.get(tid, 0)})
    return rows
