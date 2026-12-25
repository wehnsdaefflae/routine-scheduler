"""The restart recovery note's CHILD RUNS clause, READ off the dead children's directories.

Every child's transcript is still in `<run>/sub/<n>/`, so the resumed leg is told how far each one
got and where to read it instead of being sent to redo work that is on disk. Nothing is re-adopted
and nothing new is stored: the directories are the record.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core.paths import read_jsonl

#: How much of a child's last `say` the note carries: enough to recognise the step it died on,
#: since the line also names the transcript.
SAY_CAP = 160


def note_clause(run_dir: Path) -> str:
    """What the recovery note says about the children the killed leg left behind — "" when no
    child was in flight. A child that finished, or that recorded no turn, gets no line.
    """
    try:
        dirs = sorted((p for p in (run_dir / "sub").iterdir() if p.name.isdecimal()),
                      key=lambda p: int(p.name))
    except OSError:
        return ""
    if not dirs:
        return ""
    labels = _labels(run_dir)
    lines = []
    for child_dir in dirs:
        n = int(child_dir.name)
        transcript = child_dir / "transcript.jsonl"
        turns, say, finished = _progress(transcript)
        if turns and not finished:
            lines.append(_line(n, labels.get(n, ""), turns, say, transcript))
    if not lines:
        return ""
    return ("\n\nIts CHILD RUNS did not survive either — a child is a thread inside the "
            "process that died, so there is none left to wait on, to kill or to re-adopt. "
            "What they did is NOT gone; this is what their directories say right now:\n"
            + "\n".join(lines)
            + "\nRead those transcripts first and re-issue only what they do not already "
              "give you.\n")


def _labels(run_dir: Path) -> dict[int, str]:
    """The label each child was started with, by number. Read from the PARENT's transcript: a
    child's own header never records the name its parent gave it.
    """
    out: dict[int, str] = {}
    for ev in read_jsonl(run_dir / "transcript.jsonl"):
        payload = ev.get("payload") or {}
        if ev.get("type") == "child_start" and isinstance(payload.get("n"), int):
            out[payload["n"]] = str(payload.get("label") or "")
    return out


def _progress(transcript: Path) -> tuple[int, str, bool]:
    """`(highest turn recorded, the say of that turn, whether the child finished)`."""
    turns, say, finished = 0, "", False
    for ev in read_jsonl(transcript):
        if ev.get("type") == "finish":
            finished = True
        elif (ev.get("type") == "assistant_action" and isinstance(ev.get("turn"), int)
              and ev["turn"] >= turns):
            turns = ev["turn"]
            say = str((ev.get("payload") or {}).get("say") or "")
    return turns, say, finished


def _line(n: int, label: str, turns: int, say: str, transcript: Path) -> str:
    named = f" ({label})" if label else ""
    step = say[:SAY_CAP] + "…" if len(say) > SAY_CAP else say
    told = f"its last recorded step was {step!r}; " if step else ""
    return (f"- child `sub/{n}`{named} reached turn {turns}; {told}"
            f"its transcript is at {transcript} and you can read it")
