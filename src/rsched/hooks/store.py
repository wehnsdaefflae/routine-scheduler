"""The hook store — `<routines_home>/.control/hooks.jsonl`, one append-only stream.

**One writer, and it is this module.** Two mechanisms still keep their own store beside this one
and MIRROR into it (consequence reminders, run injections — the `record_*` functions below).
**REPORTS NO LONGER DO, and that is the state of the campaign:** since step 4 the hook is the
report's SOURCE (`hooks/reportproj` writes it first and derives the `reports.jsonl` row; a hook
that cannot be written REFUSES the filing), and since **step 9** the hook is also what every
report surface READS (`hooks/reportread`, behind `reports.read_reports` — the one seam about
twenty modules go through). So a defect here now refuses a report AND empties a console page:
the "a defect here is harmless" window closed long ago, and anyone weighing a change to this
module from an older reading of it will weigh it far too cheaply.

**Why the two remaining stores are still mirrored, and what it costs to cut one over.** They
have readers OUTSIDE this engine — self-audit's scripts fold the report ledger, and the reminders
store carries the per-routine fire tallies that are the evidence tuning a pattern — so a hard
cutover would invalidate the operator's own counts on the day it shipped. Reports show what the
cutover actually takes, and it is less than the campaign's plan assumed: the read seam was
already in one place, so NO caller changed. What took the work was the history — a pre-stream
backfill and then a repair of 8 mirror-era hooks carrying no disposal, without which six settled
exchanges would have read as OPEN the day the read moved.
**The lesson for the reminders cutover: the seam is cheap, the history is not.** Measure the two
stores' folds against each other BEFORE repointing anything, and repair rather than work around.

**Best-effort, always.** A mirror write that fails must never abort the run whose real work is
elsewhere — the same discipline the health stream and an unaddressed report already use. Every
function here returns the id it wrote or `""`, and swallows `OSError`. That is also why the id
is minted WITHOUT a lock-and-scan over the whole stream: the row's identity is the originating
mechanism's own id (`R<n>`, `rem-<ts>-<n>`, or the run and turn an injection arrived at), which
is already unique and already the name every other surface knows it by. A counter of our own
would be a second identity for one thing.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl, jsonl_records

from . import Hook, addressee, from_record

HOOKS_FILE = "hooks.jsonl"

#: How many bytes before the parsed offset vouch that the file was only APPENDED to since.
_TAIL = 64

#: Per stream path: (inode, mtime_ns, bytes parsed, the last `_TAIL` of them, their hooks).
_parsed: dict[str, tuple[int, int, int, bytes, tuple[Hook, ...]]] = {}
_parsed_lock = threading.Lock()


def hooks_path(routines_home: Path) -> Path:
    """The stream's path. Beside `reports.jsonl` in `.control`, because a hook is instance-wide
    freight exactly as a report is — not per-routine state.
    """
    return Path(routines_home) / ".control" / HOOKS_FILE


def append(routines_home: Path, hook: Hook) -> str:
    """Append ONE hook row; return its id, or "" when the write failed.

    No lock: `append_jsonl` writes the row in a single `write(2)` on an O_APPEND descriptor,
    which Linux appends whole, and ids are minted by the originating mechanism rather than
    from the stream — so there is no read-modify-write to serialize and nothing a concurrent
    writer can corrupt. The report ledger locks because it MINTS `R<n>` by scanning; this
    stream has no such counter.
    """
    try:
        return write(routines_home, hook)
    except OSError:
        return ""


def write(routines_home: Path, hook: Hook) -> str:
    """Append ONE hook and let an I/O failure RAISE — the writer a SOURCE needs.

    `append` swallows `OSError` because it was built when this stream was a mirror beside the
    store that mattered: bookkeeping that could fail the real write would have been a defect
    dressed as a feature. Step 4 reverses that for the mechanisms whose row is now DERIVED from
    the hook (`hooks/reportproj`): there the hook is the write, and a filing that silently kept
    only its projection would leave the two stores disagreeing — the exact failure the
    unification exists to end. Both exist on purpose; a caller picks by whether its truth is
    here.
    """
    row = hook.as_record()
    if not row.get("ts"):
        row["ts"] = now_iso()
    append_jsonl(hooks_path(routines_home), row)
    return hook.id


def read_hooks(routines_home: Path) -> tuple[Hook, ...]:
    """Every row in the stream, in order, as `Hook`s. A missing stream reads as empty.

    Append-only, so a later row about the same id is a later FACT about it, not a correction:
    folding is each reader's own business and deliberately not done here.

    ONE parse per process, extended by what was appended since: every fold reads this, and a
    whole re-parse per fold and per change peaked near ten times the file's size each time.
    SHARED — treat the tuple as immutable, and a hook's dicts too. The file is re-read whole
    when it is replaced, shrinks, or its bytes before the parsed offset changed (a hand trim
    or a restore); a line still being appended waits for its newline.
    """
    path = hooks_path(routines_home)
    try:
        st = path.stat()
    except OSError:
        return ()
    with _parsed_lock:
        ino, mtime, offset, tail, hooks = _parsed.get(str(path), (st.st_ino, 0, 0, b"", ()))
        if st.st_size == offset and ino == st.st_ino:
            if mtime == st.st_mtime_ns:
                return hooks
            return _parse_whole(path, st)        # same size, new bytes: rewritten, not appended
        try:
            with path.open("rb") as f:
                f.seek(max(offset - len(tail), 0))
                data = f.read()
        except OSError:
            return ()
        if ino != st.st_ino or st.st_size < offset or not data.startswith(tail):
            return _parse_whole(path, st)
        data = data[len(tail):]
        end = data.rfind(b"\n") + 1
        if end:
            hooks += _hooks_of(data[:end])
            _parsed[str(path)] = (ino, st.st_mtime_ns, offset + end,
                                  (tail + data[:end])[-_TAIL:], hooks)
        return hooks


def _parse_whole(path: Path, st: os.stat_result) -> tuple[Hook, ...]:
    """Parse the stream from its first byte and remember it. The caller holds `_parsed_lock`."""
    try:
        data = path.read_bytes()
    except OSError:
        return ()
    end = data.rfind(b"\n") + 1
    hooks = _hooks_of(data[:end])
    _parsed[str(path)] = (st.st_ino, st.st_mtime_ns, end, data[:end][-_TAIL:], hooks)
    return hooks


def _hooks_of(data: bytes) -> tuple[Hook, ...]:
    """The hooks in whole JSON lines, decoded leniently as `paths.read_jsonl` decodes."""
    return tuple(from_record(row) for row in jsonl_records(data.decode("utf-8", errors="replace")))


#: A REPORT has no `record_*` function here any more, and that absence is the campaign's step 4
#: (D152): the report hook is not mirrored from a ledger row, it is BUILT first and the row is
#: derived from it — `messages/reports/reportproj.py` owns that construction, and both halves must
#: come from one place or they can disagree again. The three below are the paths whose own store is
#: still the truth.


def record_reminder(routines_home: Path, *, record: dict, routine: str, run_id: str,
                    target: str = "", disposition: str = "") -> str:
    """Mirror a written consequence reminder as a hook: `trigger: match`.

    The delivery is the hook's own question, not a field the reminder store keeps: an `action`
    kind HOLDS the action (the one delivery that changes control flow), every other kind rides
    the observation at the turn boundary. Deriving it here rather than storing it twice is what
    keeps the two stores from being able to disagree.

    `target` empty means the routine set it on ITSELF — addressed `self`, because "my own
    future runs" is a real addressee and spelling it as the routine's own slug would make a
    self-hook indistinguishable from one a sibling set on it.

    `record` is the reminder's OWN record (`Reminder.as_record()`), not its fields splatted
    into keywords: a reminder IS that value, and taking it whole means the WHOLE definition
    reaches the stream (D152 step 4). Step 2 passed four fields and dropped `reach` — which
    decides whether a curated hook reaches a routine at all — and `created_run`, the only
    record of when a definition entered; a reader could not reconstruct the store from such a
    row, which is what kept this stream a mirror. The TALLIES are deliberately left out: they
    are per-routine evidence with their own writer (`reminders.record`), and mirroring a
    counter would give one number two writers — the defect this campaign removes.
    """
    from . import DEFAULT_TRIGGER_KIND, HOLDING_KINDS

    kind = str(record.get("kind") or DEFAULT_TRIGGER_KIND)
    who = addressee("routine", target) if target else addressee("self")
    payload = {"description": str(record.get("description") or ""),
               "scope": str(record.get("scope") or "")}
    for field_name in ("reach", "created_run"):
        if value := str(record.get(field_name) or ""):
            payload[field_name] = value
    return append(routines_home, Hook(
        id=str(record.get("id") or ""), source="reminder",
        trigger={"kind": "match", "match": kind, "regex": str(record.get("regex") or "")},
        addressee=who, payload=payload,
        delivery="hold_before_action" if kind in HOLDING_KINDS else "turn_boundary",
        disposition=str(disposition or record.get("disposition") or "keep"),
        origin={"routine": routine, "run_id": run_id}, ts=now_iso()))


def record_runtree(routines_home: Path, *, hook_id: str, routine: str, run_id: str,
                   turn: int, addressee: str, title: str, delivered: bool) -> str:
    """Mirror a RUN-TREE hook as a hook row: `trigger: send`, addressee `parent` or
    `child:<label>`, delivery `turn_boundary` (F695 as a case of D152,
    `engine/children/runtree.py`).

    `disposition` is `settled` when the freight was filed and `open` when the write failed —
    the one thing a reader cannot reconstruct from the two runs' transcripts, since a run-tree
    hook deliberately gets no `R<n>` row to carry it (a parent and a child are both gone in
    minutes, and an item nobody can close is the backlog pathology the ledger exists to show).
    """
    return append(routines_home, Hook(
        id=str(hook_id), source="runtree",
        trigger={"kind": "send"}, addressee=str(addressee),
        payload={"title": title}, delivery="turn_boundary",
        disposition="settled" if delivered else "open",
        origin={"routine": routine, "run_id": run_id, "turn": turn}, ts=now_iso()))


def record_injection(routines_home: Path, *, run_id: str, turn: int, via: str,
                     text: str, routine: str = "") -> str:
    """Mirror a mid-run injection as a hook: `trigger: send`, addressee `run:<run_id>`,
    delivery `turn_boundary` — consumed once, which is the disposition `settled` records.

    The id is `inj-<run_id>-t<turn>`: an injection has no id of its own anywhere in the system,
    and the run and turn it was DELIVERED at are what identifies it — the same key the
    transcript's `user_injection` event is found by. Idempotent by construction, so a replayed
    leg re-delivering the same message cannot double-count it.

    `via` is kept because it is the one thing a reader needs that the text does not say: who
    spoke. An escalation rung's directive and the operator typing in the run view arrive on the
    same seam and are not the same hook (`engine/inbox.VIAS`).
    """
    return append(routines_home, Hook(
        id=f"inj-{run_id}-t{turn}", source="injection",
        trigger={"kind": "send", "via": via},
        addressee=addressee("run", run_id), payload={"text": text},
        delivery="turn_boundary", disposition="settled",
        origin={"routine": routine, "run_id": run_id, "turn": turn}, ts=now_iso()))
