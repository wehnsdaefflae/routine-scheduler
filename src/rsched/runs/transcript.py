"""A run's TRANSCRIPT: append-only JSONL written by the engine alone, and its readers — the
offset tailer (`read_events`) and the streaming one (`stream_events`).

The event vocabulary is a CONTRACT consumed by the web renderer and the meta routines — every
type in `EVENT_TYPES` and no other. An unknown type reads as corruption to both, so the tuple
and both readers are extended together, never one alone, and no type is repurposed. A reader
sees only complete lines, from the plain file or the `.gz` retention leaves in its place.
"""

from __future__ import annotations

import gzip
import io
import json
import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO

from rsched.core.ids import now_iso

log = logging.getLogger("rsched.transcript")

EVENT_TYPES = (
    "header", "assistant_action", "observation", "question", "answer", "user_injection",
    "child_start", "child_end", "compaction", "error", "refusal", "stopping_update",
    # A finish that STOOD while declared stages went unentered — a notice,
    # never a refusal: skipping is sometimes right, going unnoticed never is.
    "stages_skipped", "finish",
    # The escalation ladder's records (engine/oversight/ladder.py): a rung leaves a trace whether it
    # fired, ruled, ruled nothing, never ran, or BROKE. `oversight_skipped` is a deliberate
    # decline; `oversight_failed` is the mechanism RAISING — the two must never share an event,
    # or a broken rung reads as a healthy decline. The directive's TEXT reaches the worker as a
    # `user_injection`, so `oversight_directive` records the VERDICT, not the prose.
    "oversight_dispatch", "oversight_directive", "oversight_skipped", "oversight_no_directive",
    "oversight_failed",
    # A PERSON stopped the call of one turn. The observation says what the RUN was
    # told; this records that somebody outside reached in, which an audit cannot otherwise
    # tell from a call that failed fast.
    "action_cancelled",
)

#: Every observation kind that means "the action did not run", with the SOURCE that held it — the
#: one table the engine's hold ledger and every reader of a run ask, so a new hold is a row here.
HOLD_SOURCES = {"reminder_hold": "reminder", "assist_hold": "rule",
                "provenance_hold": "provenance"}


def is_hold(obs: dict) -> bool:
    """Did this observation report a HELD action — one the engine did not execute?"""
    return bool(obs) and obs.get("kind") in HOLD_SOURCES


#: The kind of a refusal, and the observation field `{by, point, action, line}`, marking an action
#: the ENGINE performed for a rule (`engine/actions/perform.py`). It has no `assistant_action`: no
#: reader may pair it with one, or count it as something the run chose, did or got wrong.
PERFORMED = "hook_action"

#: The observation field marking a non-zero exit the CALLEE DECLARED informational
#: (`informational-exits:`), which was the only thing wrong with it: the call did what it was
#: asked. Stamped by `engine/observations/outcome.stamp_informational` at the one seam every
#: executed action passes, because the declaration lives in the callee's docstring and a reader
#: of the KEPT transcript cannot go back and read it.
INFORMATIONAL = "informational_exit"


def is_informational_exit(obs: dict) -> bool:
    """Did this observation's non-zero exit mean what the callee documented it to mean, rather
    than a failure? False for an unstamped observation, which is the safe direction: an exit
    nobody declared keeps counting.
    """
    return bool(obs) and bool(obs.get(INFORMATIONAL))


def is_performed(obs: dict) -> bool:
    """Did this observation come from an action performed for a rule, or refused to one?"""
    return bool(obs) and bool(obs.get(PERFORMED))


class Transcript:
    """Append-side handle. One instance per (sub)run; the engine is the only writer.

    `on_event` is an optional observer called with every event object right after it hits
    disk — the CLI's live stream. It can only watch; what lands in the file is fixed here.
    """

    def __init__(self, path: Path, on_event: Callable[[dict], None] | None = None) -> None:
        self.path = path
        self.on_event = on_event
        path.parent.mkdir(parents=True, exist_ok=True)
        # Long-lived line-buffered append handle by design (closed via close()); a
        # with-block per event would re-open the file on every write.
        self._fh: IO[str] = path.open("a", encoding="utf-8", buffering=1)

    def write(self, obj: dict) -> None:
        """Append one event object as a line, flushed before the observer sees it."""
        self._fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self._fh.flush()
        if self.on_event is not None:
            self.on_event(obj)

    def header(self, *, run_id: str, routine: str, workflow: dict, orchestrator: dict,
               depth: int = 0, parent: str | None = None, brief: str = "") -> None:
        """Write the run's first line: who it is, what it runs, and under whom."""
        self.write({"type": "header", "run_id": run_id, "routine": routine,
                    "workflow": workflow, "orchestrator": orchestrator,
                    "started": now_iso(), "depth": depth, "parent": parent,
                    **({"brief": brief} if brief else {})})

    def event(self, type_: str, payload: dict, *, turn: int | None = None,
              usage: dict | None = None, **extra: object) -> dict:
        """Append one event of a type in `EVENT_TYPES` and return the object written."""
        # engine-internal invariant (the vocabulary is a contract), not input validation
        assert type_ in EVENT_TYPES, f"unknown transcript event type {type_!r}"  # noqa: S101
        obj: dict = {"ts": now_iso(), "type": type_, "payload": payload}
        if turn is not None:
            obj["turn"] = turn
        if usage is not None:
            obj["usage"] = usage
        obj.update(extra)
        self.write(obj)
        return obj

    def close(self) -> None:
        """Close the append handle; safe to call twice."""
        try:
            self._fh.close()
        except OSError:
            pass

    def __del__(self) -> None:
        # Backstop, not the contract: owners close explicitly (the loop's finally, child
        # exit). This keeps a Transcript that never got a run — a rejected child, a test
        # fixture — from leaking its append handle.
        try:
            self.close()
        except Exception:
            pass


def open_bytes(path: Path) -> io.BufferedIOBase:
    """The transcript's BYTES — the plain file, or `<path>.gz` once retention has rotated the
    plain one away. Both hold the same bytes, so a byte offset means the same thing in either.
    Raises OSError when neither can be opened.
    """
    if path.suffix == ".gz":
        return gzip.open(path, "rb")
    rotated = path.with_suffix(path.suffix + ".gz")
    if not path.exists() and rotated.exists():
        return gzip.open(rotated, "rb")
    return path.open("rb")


def stream_events(path: Path) -> Iterator[dict]:
    """The transcript's events one at a time, from the start — a long transcript is never held
    whole. The plain file or its rotated `.gz`; a torn or non-object line is skipped.

    For a caller that only COUNTS or scans: `read_events` answers "what is new since byte N"
    with a list, which a tailer and a render need and a count does not.
    """
    try:
        fh = open_bytes(path)
    except OSError:
        return
    with fh:
        for raw in fh:
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            if isinstance(ev, dict):
                yield ev


def read_events(path: Path, offset: int = 0) -> tuple[list[dict], int]:
    """Read complete JSONL lines from byte `offset`. Returns (events, new_offset).
    A partial final line (mid-write) is held back — new_offset stops before it, so a
    concurrent reader never sees broken JSON. A rotated (.gz) transcript reads the same way:
    it never grows, so a reader that has reached its end is simply told nothing is new.

    BYTES, split at the newline byte alone, and only a COMPLETE line is decoded: text
    `splitlines()` also breaks at U+2028/U+2029/U+0085 (kept raw inside a line), and decoding an
    unfinished line can stop mid-character.
    """
    events: list[dict] = []
    try:
        fh = open_bytes(path)
    except OSError:
        return [], offset
    with fh:
        fh.seek(offset)   # a gz file seeks forward by decompressing: same bytes, same offset
        pos = offset
        for raw in fh:
            if not raw.endswith(b"\n"):
                break  # partial write in progress — retry from `pos` next poll
            pos += len(raw)
            if not raw.strip():
                continue
            try:
                ev = json.loads(raw)
            except ValueError:   # JSONDecodeError, or a complete line that is not UTF-8
                ev = None
            # Valid JSON that is not an OBJECT is as malformed as broken JSON: every reader
            # does `ev.get(...)`.
            if isinstance(ev, dict):
                events.append(ev)
            else:
                # the bytes are counted (the offset moves past it) so it is skipped exactly once
                log.warning("transcript %s: skipping malformed line ending at byte %d", path, pos)
    return events, pos
