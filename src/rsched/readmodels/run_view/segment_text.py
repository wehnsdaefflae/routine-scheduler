"""The TEXT behind each segment of the prompt bar, always saying which text it is.

- A GROWN segment (`history`, `observations`) is the message list, replayed from the transcript
  through the engine's own renderers, so its rows' token figures sum to what the bar draws.
- An always-on section is the text captured at boot (`engine/prompt/capture.py`), or "not
  recorded". It is never re-composed here: composing drains a shared store and writes transcript
  events, and the result would not be what was sent.
"""

from __future__ import annotations

from pathlib import Path
from typing import NamedTuple

from rsched.core import memo
from rsched.engine.context.compaction import estimate_input_tokens
from rsched.engine.loop import history
from rsched.engine.prompt import capture
from rsched.engine.prompt.segments import GROWN_SEGMENTS
from rsched.runs.transcript import read_events

#: What a row's `preview` is cut to. A grown segment can run to hundreds of thousands of tokens,
#: so the whole text is a second call for one row (`body`).
PREVIEW_CHARS = 400

#: What a section with no recorded text answers with: a refusal, because text presented as the
#: prompt that is not the prompt is worse than none.
NOT_RECORDED = ("text not recorded — the prompt is measured, never stored. The composed prompt "
                "is a caching contract, so nothing writes a copy of it; re-composing this "
                "section now would drain a shared store and write transcript events, and it "
                "would not be what was sent anyway. The two segments below it (history, "
                "observations) ARE on disk and are replayed verbatim.")

#: The grown segments' note: a recording, with its two caveats.
RECORDED = ("what was sent — replayed from this run's transcript through the engine's own "
            "renderers (media is not re-attached; a blocking ask's answer sits inside its own "
            "observation rather than as a message of its own)")

#: A captured section's note. The always-on prompt is composed once per leg and re-sent verbatim,
#: so one capture describes every turn of the current leg.
COMPOSED = ("what is being sent — this leg's composed section, recorded once at boot. The "
            "always-on prompt is re-sent verbatim every turn, so this is every turn of this "
            "leg; a resumed leg re-composes it and records the new text")


class _Message(NamedTuple):
    """One replayed prompt message, with the segment that counts it."""

    turn: int
    segment: str
    text: str


def page(run_dir: Path, name: str, *, offset: int = 0, limit: int = 50) -> dict:
    """One segment's rows, newest first and paged; an always-on section is a single row.

    `total` and `tokens` are the whole segment's: the figure compared against the bar must not
    change with the page.
    """
    if name not in GROWN_SEGMENTS.values():
        captured = capture.read(run_dir).get(name)
        if captured is None:
            return {"segment": name, "recorded": False, "note": NOT_RECORDED,
                    "rows": [], "total": 0, "tokens": 0}
        # `chars` is the section's true size; the captured text may itself have been cut
        row = _row(0, 0, captured["text"], chars=captured["chars"])
        return {"segment": name, "recorded": True, "note": COMPOSED, "rows": [row],
                "offset": 0, "total": 1, "tokens": row["tokens"]}
    rows = _segment_rows(run_dir)[name]
    start = max(0, offset)
    return {"segment": name, "recorded": True, "note": RECORDED,
            "rows": rows[start:start + max(1, limit)],
            "offset": start, "total": len(rows), "tokens": sum(r["tokens"] for r in rows)}


def body(run_dir: Path, name: str, index: int) -> dict:
    """One row's full text. `index` is the row's `i`, the message's position in the replayed
    list: stable as the run grows, where a turn number is shared by several messages. A row that
    is not there (a stale link) answers `missing` rather than raising.
    """
    if name not in GROWN_SEGMENTS.values():
        captured = capture.read(run_dir).get(name)
        if captured is None:
            return {"segment": name, "recorded": False, "note": NOT_RECORDED, "text": ""}
        return {"segment": name, "recorded": True, "note": COMPOSED, "i": 0, "turn": 0,
                "tokens": _tokens(captured["text"]), "truncated": captured["truncated"],
                "text": captured["text"]}
    messages = _replayed(run_dir)
    if not 0 <= index < len(messages) or messages[index].segment != name:
        return {"segment": name, "recorded": True, "note": RECORDED, "text": "",
                "missing": True}
    message = messages[index]
    return {"segment": name, "recorded": True, "note": RECORDED, "i": index,
            "turn": message.turn, "tokens": _tokens(message.text), "text": message.text}


def _segment_rows(run_dir: Path) -> dict[str, list[dict]]:
    """Every grown segment's rows, newest first. Memoized without the texts, which are too big to
    hold for every run looked at.
    """
    def compute() -> dict[str, list[dict]]:
        rows: dict[str, list[dict]] = {name: [] for name in GROWN_SEGMENTS.values()}
        for i, message in enumerate(_replayed(run_dir)):
            rows[message.segment].append(_row(i, message.turn, message.text))
        return {name: found[::-1] for name, found in rows.items()}

    return memo.memoized(f"prompt-seg-text:{run_dir}", memo.transcript_paths(run_dir), compute)


def _replayed(run_dir: Path) -> list[_Message]:
    """The run's message list, rebuilt exactly as a resume rebuilds it.

    Every `assistant_action` event yields exactly one assistant message, in order, so those take
    their turn from the event. A user message is what the engine handed back after one and takes
    that turn. Counting user messages against events instead would drift: a slash command, a
    collected child and a note boot re-authors are each recorded without a message of their own.
    """
    events, _ = read_events(run_dir / "transcript.jsonl")
    action_turns = (ev.get("turn") for ev in events if ev.get("type") == "assistant_action")
    turn = 0
    out: list[_Message] = []
    for message in history.replay_messages(events)[0]:
        if message["role"] == "assistant":
            stamped = next(action_turns, None)
            turn = stamped if isinstance(stamped, int) else turn
        out.append(_Message(turn, GROWN_SEGMENTS[message["role"]], message["content"]))
    return out


def _row(i: int, turn: int, text: str, *, chars: int | None = None) -> dict:
    """One message as the list shows it: which, how big, and roughly what."""
    size = len(text) if chars is None else chars
    return {"i": i, "turn": turn, "chars": size, "tokens": _tokens(text),
            "preview": text[:PREVIEW_CHARS], "truncated": size > PREVIEW_CHARS}


def _tokens(text: str) -> int:
    """The engine's own estimate, the unit the bar is drawn in."""
    return estimate_input_tokens([{"content": text}])
