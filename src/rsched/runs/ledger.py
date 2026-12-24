"""LEDGER.md — a routine's process record: one entry per finished top-level run leg, appended
and rotated by the ENGINE, never written by a run.

An entry is a heading `### <run_ts> · <status> · <turns> turns` (a resumed leg has `leg <n> · `
after the stamp) and the blocks under it; `HEADING` alone marks its boundary. Everything above the
first heading is the PREAMBLE and is never moved, edited or counted. When the entries pass
`MAX_BYTES`, the oldest whole entries move to `.ledger/<YYYY-MM>.md` until at most `KEEP_BYTES`
stay — never fewer than the newest, and archive first, so a crash duplicates an entry rather than
losing one.
"""

from __future__ import annotations

import re
from pathlib import Path

from rsched.core.paths import atomic_write
from rsched.sandbox import sealednames

FILE = sealednames.LEDGER_FILE
#: The engine-owned archive, one Markdown file per month of the entries' own run stamps.
ARCHIVE_DIR = sealednames.LEDGER_ARCHIVE_DIR
#: What the entries may weigh before rotation, and what rotation shortens them to. Bytes, not a
#: count: entries grow. The gap is the hysteresis that keeps rotation off most finishes.
MAX_BYTES = 32 * 1024
KEEP_BYTES = 16 * 1024
#: An entry's heading, and therefore its boundary. Group 1 is the run stamp (`ids.run_ts`).
HEADING = re.compile(r"^### (\d{8}-\d{6}) · ")


def split(text: str) -> tuple[str, list[str]]:
    """`(preamble, entries)`: the text before the first entry heading, and each entry as one
    block from its heading up to the next one. Joining them back gives `text` exactly.
    """
    preamble: list[str] = []
    entries: list[list[str]] = []
    # split on the newline byte alone (`str.splitlines` also breaks on U+2028, which a summary
    # may carry raw), keeping each line's own newline so the blocks rejoin to `text` exactly
    for line in re.findall(r"[^\n]*\n|[^\n]+$", text):
        if HEADING.match(line):
            entries.append([line])
        elif entries:
            entries[-1].append(line)
        else:
            preamble.append(line)
    return "".join(preamble), ["".join(e) for e in entries]


def guard_body(text: str) -> str:
    """`text` with every line that would read as an entry heading indented one space, so an
    entry stays one contiguous block whatever its summary contains.
    """
    return "\n".join(f" {ln}" if HEADING.match(ln) else ln for ln in text.split("\n"))


def run_ts_of(entry: str) -> str:
    """The run stamp an entry's heading names ("" for a block that is not an entry)."""
    m = HEADING.match(entry)
    return m.group(1) if m else ""


def _month(entry: str) -> str:
    ts = run_ts_of(entry)
    return f"{ts[:4]}-{ts[4:6]}"


def append(routine_dir: Path, entry: str, *, title: str) -> list[str]:
    """Append one entry (heading first) and rotate if the entries outgrew `MAX_BYTES`. A missing
    ledger is created with a `# LEDGER — <title>` line. Returns the archive files rotation
    wrote, relative to `routine_dir` (empty when nothing moved).
    """
    path = routine_dir / FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = f"# LEDGER — {title}\n\n"
    text = text.rstrip("\n") + "\n\n" if text.strip() else text   # one blank line above it
    text += entry.rstrip("\n") + "\n\n"
    preamble, entries = split(text)
    moved: dict[str, list[str]] = {}
    size = sum(len(e.encode("utf-8")) for e in entries)
    if size > MAX_BYTES:
        while len(entries) > 1 and size > KEEP_BYTES:
            oldest = entries.pop(0)
            size -= len(oldest.encode("utf-8"))
            moved.setdefault(_month(oldest), []).append(oldest)
    written: list[str] = []
    for month, chunk in moved.items():
        target = routine_dir / ARCHIVE_DIR / f"{month}.md"
        target.parent.mkdir(exist_ok=True)
        try:
            prior = target.read_text(encoding="utf-8")
        except FileNotFoundError:
            prior = f"# LEDGER archive — {title}, {month}\n\n"
        atomic_write(target, prior + "".join(chunk), mode=_mode(target))
        written.append(f"{ARCHIVE_DIR}/{month}.md")
    atomic_write(path, preamble + "".join(entries), mode=_mode(path))
    return written


def _mode(path: Path) -> int:
    """The file's own permission bits, kept across the rewrite; a new file gets 0644, so it
    is as readable as the rest of the routine dir (`atomic_write` alone would make it 0600).
    """
    try:
        return path.stat().st_mode & 0o777
    except FileNotFoundError:
        return 0o644
