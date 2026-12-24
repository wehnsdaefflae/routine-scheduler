"""A routine's inbox, ANSWER half: `inbox/answer-<qid>.json` — the one writer of that shape.

An answer shares the inbox directory and its consume-by-rename discipline with a message and
nothing else: it has no `via`, is matched by qid, and must never buy a run. This module owns
where an answer lives and what makes it readable at all; the payload's fields are its callers'.
It keeps three things: a record no reader would consume is refused at the write, a correction
never re-creates a consumed answer, and the qid in the filename is the qid in the record.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, read_json

#: The record key of a HELD answer; its value is why. A held answer waits for the operator, not
#: for a run: no run consumes it and no gate counts it, until `release` lifts the hold.
HELD = "held"


def path(routine_dir: Path, qid: str) -> Path:
    """Where `qid`'s answer waits until a run consumes it — the one spelling of the filename."""
    return Path(routine_dir) / "inbox" / f"answer-{qid}.json"


def readable(record: object) -> bool:
    """Would a reader consume this record? It needs a `text` KEY (empty text is a real answer —
    an access request decided with no prose) or a truthy `defer` (continue on the stated
    default, which carries no text by design).
    """
    return isinstance(record, dict) and ("text" in record or bool(record.get("defer")))


def held(record: object) -> str:
    """Why this answer record is held for the operator, or "" when a run may read it."""
    return str(record.get(HELD) or "") if isinstance(record, dict) else ""


def read(routine_dir: Path, qid: str) -> dict:
    """`qid`'s queued answer record, or {} when none waits."""
    record = read_json(path(routine_dir, qid))
    return record if isinstance(record, dict) else {}


def write(routine_dir: Path, qid: str, record: dict) -> Path:
    """File the answer to `qid`, atomically, and return the path it was written to.

    The qid is carried into the record and a `ts` stamped unless the caller brought one (a
    caller that returns its payload to the person who clicked needs the two times to agree).
    Raises ValueError for a record no reader would consume: it would wait in the inbox unread,
    and an answer does not even admit the run that might have noticed.
    """
    if not readable(record):
        raise ValueError(
            f"answer record for {qid!r} carries neither `text` nor `defer` — no reader would "
            f"consume it (questions.take_answer returns None, collect_deferred_answers "
            f"skips it without consuming), so it would wait in the inbox unread and unnoticed")
    target = path(routine_dir, qid)
    atomic_write_json(target, {**record, "qid": qid, "ts": str(record.get("ts") or now_iso())})
    return target


def update(routine_dir: Path, qid: str, fields: dict) -> dict | None:
    """Merge `fields` into an answer that is STILL QUEUED — the merged record, or None when
    none is. Creates nothing: correcting an answer a run already drained must not re-file it
    as a fresh decision for the next run.
    """
    current = read(routine_dir, qid)
    if not current:
        return None
    merged = {**current, **fields}
    atomic_write_json(path(routine_dir, qid), merged)
    return merged


def release(routine_dir: Path, qid: str) -> bool:
    """Lift the hold on `qid`'s queued answer so the next run reads it; False when none waits."""
    current = read(routine_dir, qid)
    if not current:
        return False
    atomic_write_json(path(routine_dir, qid), {k: v for k, v in current.items() if k != HELD})
    return True
