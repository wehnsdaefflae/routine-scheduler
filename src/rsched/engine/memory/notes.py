"""`state/notes.md` — the `note` side field, filed by the engine and handed to the next run.

A note is 1-3 SELF-CONTAINED lines worth keeping beyond the context window. It rides ANY action
at no turn cost, so insight is never priced at a dedicated turn. The engine stamps each line with
run, turn, phase and action: an ADDRESS into the transcript, never a summary of it. The file stays
ordinary run-writable state; curating a note into `.memory/` is a deliberate memory_write.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rsched.engine.actions.actionbrief import canon
from rsched.engine.loop.run_context import RunContext, work_dir
from rsched.engine.prompt import digesttail

NOTE_MAX_CHARS = 500
NOTES_FILE = "notes.md"
_HEADER = ("# Notes — findings captured via the `note` field (engine-appended, stamped; "
           "prunable — see the transcript for each note's full context)\n\n")
#: How much of the action's canonical form the stamp keeps: enough to locate the moment.
_SOURCE_CHARS = 80


def _note_of(action: dict) -> str:
    """The action's note, folded onto one line."""
    return " ".join(str(action.get("note") or "").split())


def capture(ctx: RunContext, action: dict) -> None:
    """File the action's note, if it carries one, clipped to NOTE_MAX_CHARS."""
    note = _note_of(action)
    if not note:
        return
    if len(note) > NOTE_MAX_CHARS:
        note = note[:NOTE_MAX_CHARS] + " …[truncated]"
    append_line(ctx, note, source=canon(action)[:_SOURCE_CHARS])


def clip_notice(action: dict) -> str:
    """What `capture` DROPPED, told to the author on the same turn — "" when nothing was. The
    action is never refused for it: a refusal would charge the turn the field exists to spare.
    """
    note = _note_of(action)
    if len(note) <= NOTE_MAX_CHARS:
        return ""
    return (f"\n[NOTE CLIPPED: your note was {len(note)} characters and state/notes.md kept the "
            f"first {NOTE_MAX_CHARS} — the other {len(note) - NOTE_MAX_CHARS} are on the "
            "transcript only, so the next run's digest will not carry them. A note is 1-3 "
            "self-contained lines; anything longer belongs in a file or a memory note, which "
            "you can still write this run.]")


def append_line(ctx: Any, text: str, *, source: str) -> None:
    """Append ONE stamped line, whoever writes it, so the file keeps the one shape `tail` parses.
    An open job's notes go to its own workspace, where its next briefing reads them. Never
    raises: the transcript already has the note, so a failed capture must not fail the turn.

    `ctx` is a `RunContext`, or for a run the daemon is ending the few fields read here.
    """
    stamp = f"[{ctx.run_ts} · turn {ctx.turn} · {ctx.phase or '—'} · {source}]"
    path = work_dir(ctx) / "state" / NOTES_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            if fh.tell() == 0:
                fh.write(_HEADER)
            fh.write(f"- {stamp} {text}\n")
    except (OSError, ValueError):       # a degenerate path raises ValueError before the OS does
        pass


def tail(home: Path, lines: int = 10) -> str:
    """The last `lines` notes of a routine or job workspace, newest last, for the state digest.
    Bounded in characters too, the OLDEST going first and the cut saying where the rest is.
    """
    try:
        text = (home / "state" / NOTES_FILE).read_text(encoding="utf-8")
    except OSError:
        return ""
    recent = [ln for ln in text.splitlines() if ln.startswith("- ")][-lines:]
    whole = "\n".join(recent)
    if len(whole) <= digesttail.TAIL_BUDGET:
        return whole
    kept: list[str] = []
    size = 0
    for line in reversed(recent):
        if kept and size + len(line) + 1 > digesttail.TAIL_BUDGET:
            break
        kept.append(line)
        size += len(line) + 1
    return ("\n".join(reversed(kept))
            + f"\n[... {len(whole) - size:,} more characters of older notes clipped — "
              f"state/{NOTES_FILE} holds them whole]")
