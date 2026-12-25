"""The hook stream (`.control/hooks.jsonl`) read for the whole instance: which one-shots fire
next, who spoke into which run, and whose every row is.

The pending fold comes FIRST and the ordering second: a one-shot ends with a later row about the
same id, never with an edit, so ordering raw rows would list every one that ever fired as
overdue. The parse and each fold are shared and immutable; a window is cut at every call,
because it moves while the file stands still. What actually FIRES is the request spool's to say.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core import memo
from rsched.core.stamps import instant
from rsched.hooks.model import Hook, split_addressee
from rsched.hooks.store import hooks_path, read_hooks
from rsched.messages.channels import user_authored
from rsched.scheduling.scheduleproj import TERMINAL_EVENTS, due_before, fires_at

from .hook_recipients import BANDS, QUEUES, band, by_recipient

#: The windows a reader gets by default and may ask for at most. A one-shot can be armed much
#: further out (`schedule_once.MAX_HORIZON`): the horizon bounds the reading, not the mechanism.
DEFAULT_HORIZON_H = 24
MAX_HORIZON_H = 24 * 14
DEFAULT_SINCE_H = 24
MAX_SINCE_H = 24 * 14

#: The sources whose rows were spoken INTO a run. Reports, items and reminders never are; the
#: whole-stream fold is where those are read.
DELIVERY_SOURCES = ("injection", "runtree")

#: Who speaks on each channel (`messages.channels.VIAS`), in words. An unknown channel renders as
#: its own name, so a newer build's row still reads.
VIA_WORDS = {
    "": "you, from the routine page",
    "conversation": "you, in the composer",
    "web": "you, from the run view",
    "web-converse": "you, from the run view's converse box",
    "web-audit": "you, from the audit surface",
    "report": "a report",
    "background": "a background hand-back",
    "branch": "a branch hand-back",
    "trigger": "a trigger",
    "schedule_once": "a one-shot's provenance",
    "pending": "the outcome of a queued proposal",
    "oversight": "an escalation rung",
    "hook": "another run of the run tree",
}

#: What `disposition: open` means on a run-tree row: the write failed and the message never
#: arrived. The stream is the only record of that.
UNDELIVERED_NOTE = "not delivered — the write failed"


def activity(server: ServerConfig, *, horizon_h: int = DEFAULT_HORIZON_H,
             since_h: int = DEFAULT_SINCE_H, installed: Collection[str] = ()) -> dict:
    """The three readings, with the windows they were cut for. `installed` is every routine the
    home holds, which lets the whole-stream fold tell a recipient that is gone.
    """
    return {"horizon_h": _clamp(horizon_h, MAX_HORIZON_H),
            "since_h": _clamp(since_h, MAX_SINCE_H),
            "next_fires": next_fires(server, horizon_h=horizon_h),
            "deliveries": deliveries(server, since_h=since_h),
            "whole_stream": whole_stream(server, installed)}


def next_fires(server: ServerConfig, *, now: datetime | None = None,
               horizon_h: int = DEFAULT_HORIZON_H) -> list[dict]:
    """The armed one-shots firing within `horizon_h`, soonest first, and every armed one whose
    instant has passed, marked `overdue`: the daemon has not consumed it yet.
    """
    now = now or datetime.now(UTC)
    until = now + timedelta(hours=_clamp(horizon_h, MAX_HORIZON_H))
    return [_fire_row(hook, now) for hook in due_before(_pending(server.routines_home), until)]


def deliveries(server: ServerConfig, *, since_h: int = DEFAULT_SINCE_H) -> list[dict]:
    """Everything spoken into a run in the last `since_h` hours, newest first. Stamps are whole
    seconds, so the stream's own order breaks a tie; a row whose stamp names no instant is in no
    window.
    """
    cutoff = datetime.now(UTC) - timedelta(hours=_clamp(since_h, MAX_SINCE_H))
    dated: list[tuple[datetime, int, Hook]] = []
    for position, hook in enumerate(read_hooks(server.routines_home)):
        if hook.source not in DELIVERY_SOURCES:
            continue
        when = instant(hook.ts)
        if when is not None and when >= cutoff:
            dated.append((when, position, hook))
    dated.sort(key=lambda row: (row[0], row[1]), reverse=True)
    return [_delivery_row(hook) for _when, _position, hook in dated]


def whole_stream(server: ServerConfig, installed: Collection[str] = ()) -> dict:
    """Every row of the stream by whom it concerns: `rows`, one per recipient, busiest first,
    and `bands`, how many recipients and rows each band holds. `covered` beside `total` lets a
    reader check that no row was left out.
    """
    path = hooks_path(server.routines_home)
    fleet = frozenset(installed)

    def fold() -> dict:
        hooks = read_hooks(server.routines_home)
        groups = sorted(by_recipient(hooks).items(), key=lambda kv: (-len(kv[1]), kv[0]))
        rows = [_recipient_row(recipient, theirs, fleet) for recipient, theirs in groups]
        return {"total": len(hooks), "covered": sum(len(theirs) for _who, theirs in groups),
                "rows": rows,
                "bands": {name: {"recipients": sum(1 for row in rows if row["band"] == name),
                                 "rows": sum(row["rows"] for row in rows if row["band"] == name)}
                          for name in BANDS}}

    # The fleet is the caller's knowledge, not a file the memo stats, so it is part of the key.
    return memo.memoized_shared(f"hook-whole:{path}:{','.join(sorted(fleet))}", [path], fold)


def _clamp(hours: int, most: int) -> int:
    return max(1, min(int(hours), most))


def _pending(routines_home: Path) -> list[Hook]:
    """The one-shots still armed: an arming row with no LATER ending of the same id. One armed
    again after an ending is pending again, so this is one pass in stream order.
    """
    path = hooks_path(routines_home)

    def fold() -> list[Hook]:
        armed: dict[str, Hook] = {}
        for hook in read_hooks(routines_home):
            if hook.source != "schedule_once":
                continue
            trigger = hook.trigger or {}
            if str(trigger.get("event") or "") in TERMINAL_EVENTS:
                armed.pop(hook.id, None)
            elif trigger.get("at"):
                armed[hook.id] = hook
        return list(armed.values())

    return memo.memoized_shared(f"hook-pending:{path}", [path], fold)


def _fire_row(hook: Hook, now: datetime) -> dict:
    """One armed one-shot: which routine, when, why, and who armed it."""
    _kind, slug = split_addressee(hook.addressee)
    when = fires_at(hook)
    payload = hook.payload or {}
    return {"hook": hook.id, "routine": slug,
            "fires_at": when.isoformat() if when else "",
            "reason": str(payload.get("reason") or ""),
            "requested_by": str(payload.get("requested_by") or ""),
            "overdue": bool(when and when <= now)}


def _who(hook: Hook) -> tuple[str, str, bool]:
    """Who spoke, as (channel, in words, was it a person). An injection carries its channel; a
    run-tree row's addressee says which end spoke, and a run is never a person.
    """
    if hook.source == "runtree":
        kind, name = split_addressee(hook.addressee)
        if kind == "child":
            return "hook", f"child {name}" if name else "a child run", False
        return "hook", "parent run", False
    via = str((hook.trigger or {}).get("via") or "")
    return via, VIA_WORDS.get(via, via), user_authored(via)


def _first_line(text: object) -> str:
    return next((line.strip() for line in str(text or "").splitlines() if line.strip()), "")


def _delivery_row(hook: Hook) -> dict:
    """One injection or run-tree row. `run_id` is the run spoken INTO for an injection and the
    run that SPOKE for a run-tree row, whose addressee is relative and names no run.
    """
    origin, payload = hook.origin or {}, hook.payload or {}
    via, who, person = _who(hook)
    if hook.source == "injection":
        run_id, text = split_addressee(hook.addressee)[1], payload.get("text")
    else:
        run_id, text = str(origin.get("run_id") or ""), payload.get("title")
    undelivered = hook.source == "runtree" and hook.disposition == "open"
    return {"hook": hook.id, "source": hook.source, "run_id": run_id,
            "routine": str(origin.get("routine") or ""), "turn": int(origin.get("turn") or 0),
            "via": via, "who": who, "person": person,
            "addressee": hook.addressee, "text": _first_line(text), "ts": hook.ts,
            "undelivered": undelivered,
            "undelivered_note": UNDELIVERED_NOTE if undelivered else ""}


def _recipient_row(recipient: str, hooks: list[Hook], fleet: Collection[str]) -> dict:
    """One recipient's share of the stream; `queue` marks the two a person drains."""
    return {"recipient": recipient, "rows": len(hooks),
            "sources": dict(sorted(Counter(hook.source for hook in hooks).items())),
            "newest": max((hook.ts for hook in hooks if hook.ts), default=""),
            "band": band(recipient, fleet), "queue": recipient in QUEUES}
