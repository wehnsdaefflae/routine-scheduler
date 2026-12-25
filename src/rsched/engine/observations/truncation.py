"""The observation size cap: how a large text is cut, and how a reader continues past the cut."""

from __future__ import annotations

#: The most characters of one output an observation carries.
OBS_CAP_CHARS = 8_000


def truncate(text: str, cap: int = OBS_CAP_CHARS, keep: str = "head+tail") -> tuple[str, bool]:
    """Cap a large output for its observation. `keep`:
    - "head+tail" (default): elide the MIDDLE — for failure stderr, whose traceback END is
      the repair material.
    - "head": drop the TAIL — for ordered STDOUT spilled in full to `.util_outputs/`, so a
      reader continues IN SEQUENCE; the marker names the resume point as `read_file`
      arguments (`resume_at`).
    """
    if len(text) <= cap:
        return text, False
    if keep == "head":
        marker = (f"\n[... output truncated: showing first {cap} of {len(text)} chars — "
                  f"the rest is in the spill file: read_file it with {resume_at(text, cap)} "
                  "...]\n")
        return (text[:cap] + marker), True
    head = int(cap * 0.6)
    tail = cap - head
    marker = f"\n[... output truncated: showing {cap} of {len(text)} chars (head+tail) ...]\n"
    return (text[:head] + marker + text[-tail:]), True


def resume_at(text: str, offset: int) -> str:
    """The `read_file` arguments that land on char `offset` of `text` once it is a file:
    `start_line=L` plus `start_char=C` when the offset falls inside a line.

    Counted with read_file's universal-newline semantics, because tool output is full of lone
    carriage returns (progress bars) that read_file splits on.
    """
    head = text[:offset].replace("\r\n", "\n").replace("\r", "\n")
    line = head.count("\n") + 1
    col = len(head) - (head.rfind("\n") + 1)
    return f"start_line={line}" + (f" start_char={col}" if col else "")
