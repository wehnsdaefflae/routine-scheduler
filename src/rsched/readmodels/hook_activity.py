"""HOOK ACTIVITY — the two questions the hook stream exists to answer for the INSTANCE.

`.control/hooks.jsonl` is written for every one-shot (`hooks/scheduleproj`), every mid-run
injection (`hooks/mirror.record_injection`) and every run-tree hook (`hooks/mirror.record_runtree`),
and no surface read any of those rows: `scheduleproj`'s own docstring said its reader was
"exercised by tests, not yet by a page". This module is that page's read model, and it answers
three things:

* **What fires next?** `next_fires` — the schedule-once hooks still PENDING, soonest first.
* **Who spoke into which run?** `deliveries` — injection and run-tree rows, newest first, with
  the channel rendered in words and a failed run-tree write read as undelivered.
* **What is in the stream, and whose is it?** `whole_stream` — EVERY row folded by whom it
  concerns (`hooks/hookwho`), with the count of rows the fold covered beside the stream's own
  total. The two readings above are windows on two sources; this one is the whole file, which
  is what the campaign's "one stream, one page" asks of the page that carries it.

**The pending fold comes FIRST and the ordering second, never the other way round.** A one-shot
ENDS with a later row about the same id (`fired` · `cancelled` · `skipped`), not with a change to
the arming row, so `scheduleproj.due_before` over the raw stream would list every one-shot that
ever fired as overdue. `_pending` folds the lifecycle away and `due_before` orders what is left.
For the same reason a pending row whose instant is already PAST is kept and marked, never
dropped: it is a one-shot the daemon has not consumed yet, which is a thing to see.

The stream is read ONCE per fingerprint (`readmodels/memo`, like `health.stream`): both folds and
every request share that one parse, and the windows are cut at every call because they move while
the file stands still. The lists are memoized SHARED — treat them and their rows as immutable.

The spool stays the source of what actually FIRES (`docs/schedule-once.md`): this is a reading,
and `/api/schedule/week` still scans the spool per routine.
"""

from __future__ import annotations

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

from .hookwho import BANDS, OPERATOR, TRIAGE, band, by_recipient

#: The panel's own window, and the most either side may ask for. A one-shot may be armed up to a
#: year out (`schedule_once.MAX_HORIZON`), so a horizon is a READING choice rather than a bound
#: on the mechanism; two weeks is the widest the panel offers.
DEFAULT_HORIZON_H = 24
MAX_HORIZON_H = 24 * 14
DEFAULT_SINCE_H = 24
MAX_SINCE_H = 24 * 14

#: The sources whose rows are a DELIVERY — something was spoken into a run. Reports, items and
#: reminders are not here, and the reason is what this list IS rather than a view of the stream:
#: none of them was ever delivered mid-run, so a row of theirs in "who spoke into which run"
#: would answer a different question. What used to justify the exclusion — that each of those
#: has a surface of its own — is only half true (a reminder's stream rows are read by no page),
#: so the narrowness is paid for by `whole_stream` below, which covers every row including
#: these: this reading is one window, not the stream's only reader.
DELIVERY_SOURCES = ("injection", "runtree")

#: An injection's channel IN WORDS (`engine/channels.VIAS` is the closed set it is drawn from).
#: The channel is the one thing a reader needs that the text does not say — who spoke — and a
#: raw `web-converse` says it only to someone who has read `channels.py`. A channel this table
#: does not know renders as its own name rather than as nothing: the set grows, and a row from a
#: newer build must still read.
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

#: What `disposition: open` MEANS on a run-tree row, in the words the panel shows. `mirror
#: .record_runtree` writes it when `inbox.file_message` raised: the freight never arrived, and
#: this is the only record of it anywhere — a run-tree hook deliberately gets no `R<n>` row.
UNDELIVERED_NOTE = "not delivered — the write failed"


def _stream(routines_home: Path) -> tuple[Hook, ...]:
    """Every row in the stream as `Hook`s, in order — the store's one shared parse, which both
    folds read off. SHARED: treat the tuple and its rows as immutable.
    """
    return read_hooks(routines_home)


def _pending(routines_home: Path) -> list[Hook]:
    """The schedule-once hooks still armed: an arming row (`trigger.at` set) with no LATER row
    about the same id carrying a `TERMINAL_EVENTS` event.

    Order matters, which is why this is a pass over the stream and not two set comprehensions:
    the stream is append-only, so an ending is always a later row, and an id armed AGAIN after
    an ending is pending again. Memoized on the file alone — nothing here depends on the clock.
    """
    path = hooks_path(routines_home)

    def fold() -> list[Hook]:
        armed: dict[str, Hook] = {}
        for hook in _stream(routines_home):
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
    """One pending one-shot as the panel reads it: which routine, when, why, and who armed it."""
    _kind, slug = split_addressee(hook.addressee)
    when = fires_at(hook)
    payload = hook.payload or {}
    return {"hook": hook.id,
            "routine": slug,
            "fires_at": when.isoformat() if when else "",
            "reason": str(payload.get("reason") or ""),
            "requested_by": str(payload.get("requested_by") or ""),
            # a one-shot the daemon has not consumed yet: shown as such, never dropped
            "overdue": bool(when and when <= now)}


def next_fires(server: ServerConfig, *, now: datetime | None = None,
               horizon_h: int = DEFAULT_HORIZON_H) -> list[dict]:
    """The pending one-shots firing within `horizon_h`, soonest first — plus every pending one
    whose instant is already past, marked `overdue`.

    `now` is injectable because the window is the only part of this reading that moves on its
    own; it defaults to the actual instant.
    """
    now = now or datetime.now(UTC)
    horizon_h = max(1, min(int(horizon_h), MAX_HORIZON_H))
    pending = _pending(server.routines_home)
    return [_fire_row(hook, now)
            for hook in due_before(pending, now + timedelta(hours=horizon_h))]


def _who(hook: Hook) -> tuple[str, str, bool]:
    """Who spoke, as `(via, in words, was it a person)`.

    An INJECTION carries its channel on the row (`trigger.via`) and `channels.user_authored`
    decides person from machine — one answer for every consumer, never a second list here.
    A RUN-TREE row carries no channel: the run tree IS the channel, so the addressee says who
    spoke (`parent`, `child:<label>`) and a run is never a person.
    """
    if hook.source == "runtree":
        kind, name = split_addressee(hook.addressee)
        if kind == "child":
            return "hook", f"child {name}" if name else "a child run", False
        return "hook", "parent run", False
    via = str((hook.trigger or {}).get("via") or "")
    return via, VIA_WORDS.get(via, via or "an unnamed channel"), user_authored(via)


def _first_line(text: str) -> str:
    """The freight's first line — what a one-line row can carry of it."""
    for line in str(text or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def _delivery_row(hook: Hook) -> dict:
    """One injection or run-tree row as the panel reads it.

    `run_id` is the run the row is ABOUT: for an injection the addressee (the run that was
    spoken INTO), for a run-tree hook the origin (the run that spoke, since the addressee is a
    relative address — `parent` names no run id at all).
    """
    origin = hook.origin or {}
    payload = hook.payload or {}
    via, who, person = _who(hook)
    if hook.source == "injection":
        _kind, run_id = split_addressee(hook.addressee)
        text = _first_line(str(payload.get("text") or ""))
    else:
        run_id = str(origin.get("run_id") or "")
        text = _first_line(str(payload.get("title") or ""))
    # `open` on a run-tree row is a FAILED write, not an open thread: the freight never arrived.
    undelivered = hook.source == "runtree" and hook.disposition == "open"
    return {"hook": hook.id, "source": hook.source, "run_id": run_id,
            "routine": str(origin.get("routine") or ""),
            "turn": int(origin.get("turn") or 0),
            # the channel VERBATIM as the row carries it, beside the words — a reader needs the
            # sentence, a filter needs the name, and deriving one from the other is not a reader's
            # business
            "via": via, "who": who, "person": person,
            "addressee": hook.addressee, "text": text, "ts": hook.ts,
            "undelivered": undelivered,
            "undelivered_note": UNDELIVERED_NOTE if undelivered else ""}


def deliveries(server: ServerConfig, *, since_h: int = DEFAULT_SINCE_H) -> list[dict]:
    """Everything spoken into a run in the last `since_h` hours, newest first.

    A row whose stamp names no instant cannot sit inside a window and is left out — the same
    rule `health.stream` applies, for the same reason: a stamp that says nothing must not sort
    as imminent (`readmodels/stamps`).

    The stream's own ORDER breaks a tie, which is load-bearing rather than tidy: `ids.now_iso`
    writes to the second, two hooks in one second are ordinary (a run-tree hand-back and the
    injection it caused), and a plain stable sort would then put the OLDEST of them first in a
    list whose whole claim is "newest first". The later row in an append-only stream IS the
    later fact.
    """
    since_h = max(1, min(int(since_h), MAX_SINCE_H))
    cutoff = datetime.now(UTC) - timedelta(hours=since_h)
    dated: list[tuple[datetime, int, Hook]] = []
    for position, hook in enumerate(_stream(server.routines_home)):
        if hook.source not in DELIVERY_SOURCES:
            continue
        when = instant(hook.ts)
        if when is not None and when >= cutoff:
            dated.append((when, position, hook))
    dated.sort(key=lambda row: (row[0], row[1]), reverse=True)
    return [_delivery_row(hook) for _when, _position, hook in dated]


def whole_stream(server: ServerConfig, installed: Collection[str] = ()) -> dict:
    """EVERY row of the stream, folded by whom it concerns — the reading that makes this page
    the stream's page rather than one view of a minority of it.

    The campaign's premise is a measurement: the stream carries the report ledger this page
    lists AND the findings and decisions beside it AND everything the two readings above
    answer, and until this fold existed each surface read one slice. So the fold answers for
    all of it at once — per recipient, how many rows and of which sources, and when the newest
    one landed — and it reports its own `covered` against the stream's `total`, which is what
    turns "one stream, one page" from a claim into something a reader can check. The two
    numbers are equal by construction here; a later step that adds a source without teaching
    `hookwho` about it would show up as the gap rather than as silence.

    `rows` is ordered by weight (most rows first, then the recipient's name so equal counts do
    not shuffle between reads), because the question this answers is where the instance's
    traffic actually is. `TRIAGE` and `OPERATOR` are groups of their own — they are the two
    queues that name work for a person, so folding them into a routine's row would hide them.

    Each row also carries its BAND (`hooks/hookwho.band`) and `bands` carries the per-band
    count, because weight alone is not readable past a few dozen recipients: measured on the
    live instance the fold was 75 rows, and the two queues a person has to drain sat
    interleaved with ~41 recipients the fleet no longer holds (a retired routine, a finished
    conversation run — 1,391 rows that nothing will ever read). `installed` is what makes that
    judgement possible, and it is the caller's: without it every non-queue recipient is `live`.

    Memoized on the stream's own fingerprint like every other fold here: nothing in it moves
    while the file stands still, so it costs one parse per append and not one per request.
    """
    path = hooks_path(server.routines_home)
    fleet = frozenset(installed)

    def fold() -> dict:
        hooks = _stream(server.routines_home)
        groups = by_recipient(hooks)
        rows: list[dict] = []
        counts: dict[str, int] = {}
        for recipient, rows_of in groups.items():
            sources: dict[str, int] = {}
            for hook in rows_of:
                sources[hook.source] = sources.get(hook.source, 0) + 1
            newest = max((hook.ts for hook in rows_of if hook.ts), default="")
            counts[recipient] = len(rows_of)
            rows.append({"recipient": recipient, "rows": len(rows_of),
                         "sources": dict(sorted(sources.items())), "newest": newest,
                         # WHICH BAND, so the list can be read down the page: the queues a
                         # person drains, the routines the fleet still holds, and the
                         # recipients that are gone (`hooks/hookwho.band`)
                         "band": band(recipient, fleet),
                         # the two queues a HUMAN drains, named as such: a reader scanning this
                         # list needs to know which rows are somebody's to act on
                         "queue": recipient in (TRIAGE, OPERATOR)})
        # sorted on the counts gathered alongside rather than on the row's own value: a served
        # row is a `dict` of mixed types, so a key reading `row["rows"]` is an `object` to the
        # type checker and the negation it needs is not defined on one
        rows.sort(key=lambda row: (-counts[str(row["recipient"])], str(row["recipient"])))
        bands = {name: [row for row in rows if row["band"] == name] for name in BANDS}
        return {"total": len(hooks), "covered": sum(counts.values()), "rows": rows,
                # the same rows a second time would double the payload, so each band carries
                # its own COUNTS and the panel reads `rows` for the bodies it renders
                "bands": {name: {"recipients": len(group),
                                 "rows": sum(int(row["rows"]) for row in group)}
                          for name, group in bands.items()}}

    # The fleet joins the key: it is the CALLER's knowledge, not a file this fold stats, so a
    # routine deleted between two requests would otherwise keep reading `live` until the stream
    # itself next changed — and the stream is exactly what a deleted routine stops appending to.
    key = f"hook-whole:{path}:{','.join(sorted(fleet))}"
    return memo.memoized_shared(key, [path], fold)


def activity(server: ServerConfig, *, horizon_h: int = DEFAULT_HORIZON_H,
             since_h: int = DEFAULT_SINCE_H, installed: Collection[str] = ()) -> dict:
    """Every list, with the windows they were read for — the panel's whole payload.

    `installed` is every routine the home holds, which only the caller knows; it is what lets
    the whole-stream fold say which recipients are GONE (`hooks/hookwho.band`).
    """
    return {"horizon_h": max(1, min(int(horizon_h), MAX_HORIZON_H)),
            "since_h": max(1, min(int(since_h), MAX_SINCE_H)),
            "next_fires": next_fires(server, horizon_h=horizon_h),
            "deliveries": deliveries(server, since_h=since_h),
            "whole_stream": whole_stream(server, installed)}
