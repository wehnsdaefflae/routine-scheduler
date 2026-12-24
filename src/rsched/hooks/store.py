"""The hook stream — `<routines_home>/.control/hooks.jsonl`, append-only, written only here.

A row's id is its mechanism's own (`R<n>`, `rem-<ts>-<n>`, the run and turn of an injection),
so nothing is minted from the stream and an append needs no lock. Reports and items are
SOURCED here — their hook is written first, with `write`, and a failure refuses the filing —
and every report surface reads the stream; a mechanism that only mirrors uses `append`, which
never raises into the work it records. A later row about an id is a later FACT, never a
correction: folding is each reader's own business.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl, jsonl_records

from .model import Hook, from_record

HOOKS_FILE = "hooks.jsonl"

#: How many bytes before the parsed offset vouch that the file was only APPENDED to since.
_TAIL = 64

#: Per stream path: (inode, mtime_ns, bytes parsed, the last `_TAIL` of them, their hooks).
_parsed: dict[str, tuple[int, int, int, bytes, tuple[Hook, ...]]] = {}
_parsed_lock = threading.Lock()


def hooks_path(routines_home: Path) -> Path:
    """The stream's path — in `.control`, because a hook is instance-wide freight, not
    per-routine state.
    """
    return Path(routines_home) / ".control" / HOOKS_FILE


def write(routines_home: Path, hook: Hook) -> str:
    """Append ONE hook and return its id; an I/O failure RAISES — the writer of a mechanism
    whose truth is this stream. A hook without a `ts` is stamped now.

    Lock-free: the row goes out in a single `write(2)` on an O_APPEND descriptor, which Linux
    appends whole, and there is no read-modify-write to serialize.
    """
    row = hook.as_record()
    if not row.get("ts"):
        row["ts"] = now_iso()
    append_jsonl(hooks_path(routines_home), row)
    return hook.id


def append(routines_home: Path, hook: Hook) -> str:
    """`write`, best-effort: the hook's id, or "" when the write failed — the writer of a
    mirror, whose row must never fail the real work it records.
    """
    try:
        return write(routines_home, hook)
    except OSError:
        return ""


def read_hooks(routines_home: Path) -> tuple[Hook, ...]:
    """Every row in the stream, in order, as `Hook`s. A missing stream reads as empty.

    ONE parse per process, extended by what was appended since. The result is SHARED — treat
    the tuple as immutable, and a hook's dicts too. The file is read whole again when it is
    replaced, shrinks, or its bytes before the parsed offset changed (a hand trim, a restore);
    a line still being appended waits for its newline.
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
