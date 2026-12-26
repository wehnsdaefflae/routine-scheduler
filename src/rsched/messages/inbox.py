"""A routine's inbox, MESSAGE half: `inbox/msg-<stem>.json`, freight queued for a run.

`file_message` is the one writer of the shape, so every channel shares one `ts` spelling, one
uniqueness rule and the closed `channels.VIAS` check. A fresh run's boot drains every message; a
live turn boundary and a resumed leg's boot take only `channels.LIVE_MESSAGE_VIAS`. Consumption
is a RENAME into the run's `consumed/`, never a partial read. Every scanner selects `msg-*.json`
— never "whatever is not an answer", which would also match an atomic write's temp file. The
drain and `rewrite_message` share one lock, so a rewrite cannot re-create a consumed message.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, file_lock, read_json

from . import channels

log = logging.getLogger("rsched.inbox")

#: The lock the drain and `rewrite_message` share. A dotfile, so no `msg-*` scan sees it.
LOCK_NAME = ".lock"


def consume(path: Path, consumed_dir: Path) -> None:
    """Move one inbox file into `consumed_dir`, under a free name — the audit trail of what a
    run took. Both inbox shapes are consumed this way.
    """
    consumed_dir.mkdir(parents=True, exist_ok=True)
    target = consumed_dir / path.name
    n = 1
    while target.exists():
        target = consumed_dir / f"{path.stem}.{n}{path.suffix}"
        n += 1
    path.rename(target)


def queued(routine_dir: Path) -> Iterator[tuple[Path, dict | None]]:
    """Every queued message file with its record, oldest first, consuming nothing. The record
    is None for a file that does not read as a JSON object.
    """
    inbox = routine_dir / "inbox"
    if not inbox.is_dir():
        return
    for path in sorted(inbox.glob("msg-*.json")):
        obj = read_json(path)
        yield path, obj if isinstance(obj, dict) else None


def named(directory: Path, prefix: str) -> Iterator[dict]:
    """The records in `directory` — an inbox, or a run's `consumed/` — that were filed under a
    `name` starting with `prefix`. An unreadable file is passed over; nothing is consumed.
    """
    for path in directory.glob(f"msg-{prefix}*.json"):
        obj = read_json(path)
        if isinstance(obj, dict):
            yield obj


def optional_freight(obj: dict) -> dict:
    """The OPTIONAL keys a message record carries when it has them — `attachments` and the
    `report` id of a delivered report — in one spelling, for every reader of the shape.

    Absent rather than empty: a reader tests presence, and a malformed `attachments` value is
    dropped here rather than rendered on one page and raised on another.
    """
    out: dict = {}
    attachments = obj.get("attachments")
    if isinstance(attachments, list) and attachments:
        out["attachments"] = [str(a) for a in attachments]
    if obj.get("report"):
        out["report"] = str(obj["report"])
    return out


def _delivered(obj: dict) -> dict:
    """One drained record as its consumer receives it (`drain_messages`)."""
    item: dict = {"text": str(obj["text"]), "via": str(obj.get("via") or ""),
                  "attachments": [str(a) for a in (obj.get("attachments") or [])]}
    if obj.get("source"):
        item["source"] = str(obj["source"])
    if obj.get("command"):
        item["command"] = True
    for key in ("handback", "refusal_flag"):
        if isinstance(obj.get(key), dict):
            item[key] = dict(obj[key])
    if obj.get("report"):
        item["report"] = str(obj["report"])
        item["from"] = str(obj.get("from") or "")
        for mark in ("closes", "no_reply"):
            if obj.get(mark) is True:
                item[mark] = True
    return item


def drain_messages(routine_dir: Path, consumed_dir: Path,
                   *, vias: tuple[str, ...] | None = None) -> list[dict]:
    """Consume the queued messages, oldest first, and return them; answer files are left alone.

    With `vias` only messages on those channels are taken and everything else stays queued,
    untouched, for the next fresh run's boot (`vias=None`), which drains all. Each item is
    `{"text", "via", "attachments": [rel, ...]}` plus `source` where the writer
    named one and the keys its channel added: `command` (a
    slash command the engine executes instead of injecting), `handback` (`{slug, name, paths}`
    of a branch or detached task), `refusal_flag` (a reply the operator re-sent as a refusal),
    and for a delivered report `report` (its id), `from` (the sender) and its `closes` /
    `no_reply` marks. `via` is what tells the consumer whether a PERSON wrote the text.

    A file that cannot be read is left for the next drain; a readable one that is not a message
    is consumed without injection, so it cannot loop.
    """
    inbox = routine_dir / "inbox"
    if not inbox.is_dir():
        return []
    out: list[dict] = []
    with file_lock(inbox / LOCK_NAME):
        for path in sorted(inbox.glob("msg-*.json")):
            try:
                raw = path.read_text(encoding="utf-8")
            except OSError as exc:   # transiently unreadable — never consume blind
                log.warning("inbox: cannot read %s (%s) — leaving it for the next drain",
                            path.name, exc)
                continue
            try:
                obj = json.loads(raw)
            except ValueError:
                obj = None
            if vias is not None and not (isinstance(obj, dict)
                                         and str(obj.get("via") or "") in vias):
                continue   # not live-deliverable — stays queued for the next fresh run's boot
            if isinstance(obj, dict) and obj.get("text"):
                out.append(_delivered(obj))
            else:
                log.warning("inbox: %s is not a message file — consumed without injection",
                            path.name)
            consume(path, consumed_dir)
    return out


def has_pending_messages(routine_dir: Path, *, vias: tuple[str, ...] | None = None,
                         include_closures: bool = True,
                         on_unparseable: bool = False) -> bool:
    """Is anything waiting in this routine's inbox? The ONE predicate; callers differ on:

    - `vias` — the channels that count; None counts every channel.
    - `include_closures` — whether a report that only CLOSES a thread counts. The run gate says
      no: a closure is the end of work, and firing runs for closures chains.
    - `on_unparseable` — what a file that is not a message counts AS. The run gate is fail-OPEN
      (a spurious run costs a run, a missed one is silence); a live run is fail-CLOSED like the
      drain, because counting freight the drain never delivers makes a wait spin forever.

    Answer files are never counted: an answer must not buy a run.
    """
    for _path, obj in queued(routine_dir):
        if obj is None or not obj.get("text"):
            if on_unparseable:
                return True
            continue
        if vias is not None and str(obj.get("via") or "") not in vias:
            continue
        if not include_closures and obj.get("closes") is True:
            continue
        return True
    return False


def queued_freight(routine_dir: Path, *, exclude_vias: tuple[str, ...]) -> list[dict]:
    """What WAITS in this routine's inbox that the current leg may not consume — one row per
    file, consuming nothing: `{"file", "via", "ts", "text"}`, plus `report` and `from` for a
    delivered report.

    A leg that is not a fresh boot is TOLD what waits for the next fresh run, never handed it.
    `text` is the first line only — enough to recognise, not to act on — and the row carries no
    attachments by design.
    """
    out: list[dict] = []
    for path, obj in queued(routine_dir):
        if obj is None or not obj.get("text"):
            continue
        via = str(obj.get("via") or "")
        if via in exclude_vias:
            continue
        # `next(…, "")`, not `[0]`: a whitespace-only text has no first line
        out.append({"file": path.name, "via": via, "ts": str(obj.get("ts") or ""),
                    "text": next(iter(str(obj["text"]).strip().splitlines()), ""),
                    **({"report": str(obj["report"]), "from": str(obj.get("from") or "")}
                       if obj.get("report") else {})})
    return out


def file_message(routine_dir: Path, text: str, *, source: str = "",
                 via: str = "", extra: dict | None = None, name: str = "") -> Path:
    """Queue TEXT as freight for a run — the ONE writer of the `msg-*` shape.

    `via` decides WHEN it is consumed (`channels`), so it must name a channel `channels.VIAS`
    knows: an unknown one is refused rather than filed on a policy nobody chose. `extra` is
    merged into the record for the keys ONE channel adds on top of the shape. `name` is the
    stem without the `msg-` prefix, for a channel whose filename is an idempotency KEY (a
    report delivery is `rep-<id>`, so its sender can retract it while queued); the default is
    unique, because `now_iso()` is second-resolution.
    """
    if via not in channels.VIAS:
        raise ValueError(f"unknown inbox via {via!r} — delivery policy is decided by this "
                         f"value, so a writer names one of {sorted(channels.VIAS)} "
                         f"(see channels.VIAS)")
    ts = now_iso()
    stem = name or f"{ts.replace(':', '')}-{uuid.uuid4().hex[:8]}"
    path = routine_dir / "inbox" / f"msg-{stem}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, {"text": text, "ts": ts,
                             **({"source": source} if source else {}),
                             **({"via": via} if via else {}),
                             **(extra or {})})
    return path


def rewrite_message(path: Path, edit: Callable[[dict], dict]) -> dict:
    """Rewrite one still-QUEUED message in place — the same file, so its queue position holds —
    and return what was written. `edit` maps the record as it is NOW to its new form.

    Raises LookupError once a drain has taken the file. The check and the write sit under the
    drain's lock, because an atomic write CREATES a missing path and would resurrect a
    just-consumed message.
    """
    with file_lock(path.parent / LOCK_NAME):
        prev = read_json(path)
        if isinstance(prev, dict):
            rec = edit(prev)
            atomic_write_json(path, rec)
            return rec
    raise LookupError(f"{path.name} is no longer queued")
